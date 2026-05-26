"""Per-entity O_EXCL lease for dominion-breaker.

Lease files live at ``<root>/.dominion/leases/<Entity>.lease`` and contain
JSON with the schema::

    {"agent": "<id>", "ts": <epoch float>, "ttl": <seconds float>}

File creation with ``O_EXCL`` is the atomic claim: the kernel ensures only one
caller succeeds, so no additional locking is needed.

Expiry semantics: a lease is *expired* when ``now() - ts >= ttl``.  A ttl of 0
means the lease is immediately expired the instant it is read back.

No third-party runtime dependencies — stdlib only.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

from dominion_breaker.ledger._names import validate_entity_name

_DEFAULT_TTL: float = 3600.0  # 1 hour


class LeaseError(Exception):
    """Raised when a lease operation cannot be completed.

    Possible causes:
    - Claiming an entity already held by a *different* agent (not expired).
    - Releasing an entity held by a *different* agent.
    """


class LeaseManager:
    """Manage per-entity O_EXCL leases under *root*.

    Parameters
    ----------
    root:
        Workspace root.  Lease files are placed at
        ``<root>/.dominion/leases/<Entity>.lease``.
    now:
        Optional callable that returns the current epoch as a float.
        Injected for deterministic testing; defaults to ``time.time``.
    """

    def __init__(self, root: Path, *, now: Callable[[], float] | None = None) -> None:
        import time as _time

        self._root = Path(root)
        self._now: Callable[[], float] = now if now is not None else _time.time

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _lease_path(self, entity: str) -> Path:
        # The name becomes a path segment; reject traversal (see _names.py).
        validate_entity_name(entity)
        return self._root / ".dominion" / "leases" / f"{entity}.lease"

    def _read_lease(self, path: Path) -> dict | None:
        """Read and parse a lease file; return None if it does not exist.

        A corrupt (non-JSON) lease file is reported as :class:`LeaseError`
        rather than crashing with a raw ``JSONDecodeError`` — the caller (and
        ultimately the CLI) can then surface a clean, actionable message.
        """
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        try:
            return json.loads(text)
        except (json.JSONDecodeError, ValueError) as exc:
            raise LeaseError(
                f"lease file {path} is corrupt ({exc}); remove it to reclaim the entity"
            ) from exc

    def _is_expired(self, data: dict) -> bool:
        """Return True if the lease has outlived its TTL."""
        return (self._now() - data["ts"]) >= data["ttl"]

    def _write_lease(self, path: Path, agent: str, ttl: float) -> None:
        """Atomically create a new lease file using O_EXCL.

        Raises ``FileExistsError`` if the file already exists.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"agent": agent, "ts": self._now(), "ttl": ttl})
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        try:
            os.write(fd, payload.encode())
        finally:
            os.close(fd)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def claim(self, entity: str, agent: str, ttl: float = _DEFAULT_TTL) -> None:
        """Claim *entity* for *agent*.

        Behaviour matrix:

        - No existing lease → create with ``O_EXCL``, succeed.
        - Existing lease, same agent → idempotent success (no file rewrite).
        - Existing lease, different agent, expired → overwrite, succeed.
        - Existing lease, different agent, not expired → raise ``LeaseError``.

        Parameters
        ----------
        entity:
            The domain entity name (e.g. ``"Order"``).
        agent:
            Opaque agent identifier string.
        ttl:
            Lease duration in seconds (default 3600).  ``ttl=0`` means the
            lease expires immediately upon creation.

        Raises
        ------
        LeaseError
            When the entity is already held by a different, non-expired agent.
        """
        path = self._lease_path(entity)
        path.parent.mkdir(parents=True, exist_ok=True)

        while True:
            try:
                self._write_lease(path, agent, ttl)
                return  # success — we created the file
            except FileExistsError:
                # File exists; inspect the current holder.
                data = self._read_lease(path)
                if data is None:
                    # Vanished between the O_EXCL failure and our read
                    # (e.g. another agent released it) — retry.
                    continue

                holder = data["agent"]
                if holder == agent:
                    # Idempotent: we already own this lease.
                    return

                if self._is_expired(data):
                    # Expired lease — remove and retry with O_EXCL.
                    try:
                        path.unlink()
                    except FileNotFoundError:
                        pass  # already gone — retry
                    continue

                # Held by a different agent and not expired.
                raise LeaseError(f"Entity {entity!r} is already claimed by {holder!r}.")

    def release(self, entity: str, agent: str) -> None:
        """Release the lease on *entity* if held by *agent*.

        Parameters
        ----------
        entity:
            The domain entity name.
        agent:
            Must match the current holder; otherwise ``LeaseError`` is raised.

        Raises
        ------
        LeaseError
            When the lease is held by a *different* agent.

        Notes
        -----
        If no lease exists the call is a silent no-op (idempotent release).
        """
        path = self._lease_path(entity)
        data = self._read_lease(path)
        if data is None:
            return  # no lease — no-op

        holder = data["agent"]
        if holder != agent:
            raise LeaseError(
                f"Cannot release entity {entity!r}: held by {holder!r}, not {agent!r}."
            )

        try:
            path.unlink()
        except FileNotFoundError:
            pass  # already gone — treat as released

    def owner(self, entity: str) -> str | None:
        """Return the current (non-expired) owner of *entity*, or ``None``.

        Returns ``None`` when:
        - No lease file exists.
        - The lease file exists but is expired.
        """
        path = self._lease_path(entity)
        data = self._read_lease(path)
        if data is None:
            return None
        if self._is_expired(data):
            return None
        return data["agent"]
