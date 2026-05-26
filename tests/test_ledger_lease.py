"""Tests for dominion_breaker.ledger.lease — per-entity O_EXCL lease.

Schema: .dominion/leases/<Entity>.lease  (JSON)
  {"agent": "<id>", "ts": <epoch float>, "ttl": <seconds float>}

TDD: these tests are written BEFORE the implementation.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from dominion_breaker.ledger.lease import LeaseError, LeaseManager

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_manager(tmp_path: Path, now_fn=None) -> LeaseManager:
    """Return a LeaseManager rooted at *tmp_path*."""
    if now_fn is not None:
        return LeaseManager(tmp_path, now=now_fn)
    return LeaseManager(tmp_path)


# ---------------------------------------------------------------------------
# Basic claim / release
# ---------------------------------------------------------------------------


class TestFirstClaim:
    def test_first_claim_succeeds(self, tmp_path: Path) -> None:
        """claim() for a fresh entity returns without raising."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A")  # must not raise

    def test_lease_file_created(self, tmp_path: Path) -> None:
        """A lease file is created under .dominion/leases/<Entity>.lease."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A")
        lease_path = tmp_path / ".dominion" / "leases" / "Order.lease"
        assert lease_path.exists(), "lease file must be created on claim"

    def test_lease_file_json_schema(self, tmp_path: Path) -> None:
        """Lease file contains JSON with agent, ts, and ttl keys."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A", ttl=300)
        lease_path = tmp_path / ".dominion" / "leases" / "Order.lease"
        data = json.loads(lease_path.read_text())
        assert data["agent"] == "agent-A"
        assert isinstance(data["ts"], (int, float))
        assert data["ttl"] == 300

    def test_owner_after_claim(self, tmp_path: Path) -> None:
        """owner() returns the claiming agent after a successful claim."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A")
        assert lm.owner("Order") == "agent-A"

    def test_owner_no_lease_returns_none(self, tmp_path: Path) -> None:
        """owner() returns None when no lease file exists."""
        lm = _make_manager(tmp_path)
        assert lm.owner("Order") is None


# ---------------------------------------------------------------------------
# Duplicate claim (contention)
# ---------------------------------------------------------------------------


class TestDuplicateClaim:
    def test_second_claim_different_agent_raises(self, tmp_path: Path) -> None:
        """A second claim by a DIFFERENT agent raises LeaseError."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A")
        with pytest.raises(LeaseError):
            lm.claim("Order", "agent-B")

    def test_second_claim_same_agent_idempotent(self, tmp_path: Path) -> None:
        """A second claim by the SAME agent is idempotent — no error."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A")
        lm.claim("Order", "agent-A")  # must not raise

    def test_leaseerror_message_contains_holder(self, tmp_path: Path) -> None:
        """LeaseError message names the current holder for diagnostics."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A")
        with pytest.raises(LeaseError, match="agent-A"):
            lm.claim("Order", "agent-B")

    def test_different_entities_independent(self, tmp_path: Path) -> None:
        """Claiming two different entities by different agents both succeed."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A")
        lm.claim("Product", "agent-B")  # different entity — must not raise
        assert lm.owner("Order") == "agent-A"
        assert lm.owner("Product") == "agent-B"


# ---------------------------------------------------------------------------
# Release
# ---------------------------------------------------------------------------


class TestRelease:
    def test_release_by_holder_clears_lease(self, tmp_path: Path) -> None:
        """release() by the holder removes the lease file."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A")
        lm.release("Order", "agent-A")
        lease_path = tmp_path / ".dominion" / "leases" / "Order.lease"
        assert not lease_path.exists(), "lease file must be removed on release"

    def test_release_allows_reclaim_by_other_agent(self, tmp_path: Path) -> None:
        """After release, another agent can successfully claim the entity."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A")
        lm.release("Order", "agent-A")
        lm.claim("Order", "agent-B")  # must not raise
        assert lm.owner("Order") == "agent-B"

    def test_release_by_non_holder_raises(self, tmp_path: Path) -> None:
        """release() by an agent that does NOT hold the lease raises LeaseError."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A")
        with pytest.raises(LeaseError):
            lm.release("Order", "agent-B")

    def test_release_no_lease_is_noop(self, tmp_path: Path) -> None:
        """release() when no lease exists is a silent no-op."""
        lm = _make_manager(tmp_path)
        lm.release("Order", "agent-A")  # must not raise

    def test_owner_after_release_is_none(self, tmp_path: Path) -> None:
        """owner() returns None after the lease has been released."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A")
        lm.release("Order", "agent-A")
        assert lm.owner("Order") is None


# ---------------------------------------------------------------------------
# TTL expiry
# ---------------------------------------------------------------------------


class TestTTLExpiry:
    def test_expired_lease_can_be_reclaimed(self, tmp_path: Path) -> None:
        """An expired lease (ttl elapsed) can be claimed by a new agent."""
        # Use an injectable clock: first call returns t0, later calls return t0 + 1000
        t0 = time.time()
        calls = [0]

        def fake_now() -> float:
            calls[0] += 1
            # First call (during claim) = t0; subsequent calls = t0 + 1000
            return t0 if calls[0] == 1 else t0 + 1000.0

        lm = _make_manager(tmp_path, now_fn=fake_now)
        lm.claim("Order", "agent-A", ttl=10)  # lease ts = t0, ttl = 10s

        # Second call to lm.claim uses fake_now() which now returns t0+1000 (> t0+10)
        lm.claim("Order", "agent-B", ttl=10)  # must succeed: expired
        assert lm.owner("Order") == "agent-B"

    def test_non_expired_lease_still_rejected(self, tmp_path: Path) -> None:
        """A lease that has NOT expired is still rejected for a different agent."""
        t0 = time.time()

        def fake_now() -> float:
            return t0  # time never moves → lease never expires

        lm = _make_manager(tmp_path, now_fn=fake_now)
        lm.claim("Order", "agent-A", ttl=300)
        with pytest.raises(LeaseError):
            lm.claim("Order", "agent-B", ttl=300)

    def test_zero_ttl_always_expired(self, tmp_path: Path) -> None:
        """A ttl=0 lease is immediately expired and can be overridden at once."""
        lm = _make_manager(tmp_path)
        lm.claim("Order", "agent-A", ttl=0)
        # No sleep needed: ttl=0 means now - ts >= ttl immediately (ts == now, 0 >= 0)
        lm.claim("Order", "agent-B", ttl=300)  # must succeed
        assert lm.owner("Order") == "agent-B"

    def test_expired_lease_owner_returns_none(self, tmp_path: Path) -> None:
        """owner() on an expired lease returns None (treats it as unowned)."""
        t0 = time.time()
        calls = [0]

        def fake_now() -> float:
            calls[0] += 1
            return t0 if calls[0] == 1 else t0 + 1000.0

        lm = _make_manager(tmp_path, now_fn=fake_now)
        lm.claim("Order", "agent-A", ttl=10)
        assert lm.owner("Order") is None  # expired → treated as unowned
