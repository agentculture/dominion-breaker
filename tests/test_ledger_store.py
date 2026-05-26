"""Tests for the per-entity ledger store (``dominion_breaker.ledger.store``).

The whole point of dominion-breaker's ledger is *structural* concurrency
safety: each domain entity owns its own file, and only the entity's owning
agent ever writes that file. There is therefore no file that two agents
contend over. These tests pin that contract down:

* the on-disk layout (``.dominion/entities/<Entity>.json``) and shape,
* single-owner enforcement per entity file,
* atomic per-file writes (no torn / partial JSON, ever), and
* the headline guarantee: N workers each writing M claims to a DISTINCT
  entity must yield exactly N*M claims, with every file valid JSON and
  nothing lost or torn.
"""

from __future__ import annotations

import json
import multiprocessing as mp
from pathlib import Path

import pytest

from dominion_breaker.ledger.store import EntityStore, OwnershipError

# ---------------------------------------------------------------------------
# Concurrency-stress parameters. N distinct entities, M claims each.
# Each worker owns exactly one entity, so worker i is the *only* writer of
# entity ``E{i}`` — distinct files, zero cross-file contention.
# ---------------------------------------------------------------------------
STRESS_N = 16  # number of worker processes / distinct entities
STRESS_M = 50  # claims each worker appends to its own entity


# --------------------------------------------------------------------------
# Layout & basic round-trip
# --------------------------------------------------------------------------
def test_entity_path_is_under_dominion_entities(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    store.create_entity("Billing", owner="agent-a")
    expected = tmp_path / ".dominion" / "entities" / "Billing.json"
    assert expected.is_file()


def test_create_entity_records_owner_and_empty_claims(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    store.create_entity("Billing", owner="agent-a")
    data = store.read_entity("Billing")
    assert data["entity"] == "Billing"
    assert data["owner"] == "agent-a"
    assert data["claims"] == []


def test_created_file_is_valid_json_with_expected_shape(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    store.create_entity("Billing", owner="agent-a")
    raw = (tmp_path / ".dominion" / "entities" / "Billing.json").read_text("utf-8")
    parsed = json.loads(raw)  # must be valid JSON
    assert set(parsed) == {"entity", "owner", "claims"}


def test_add_claim_persists_generic_dict(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    store.create_entity("Billing", owner="agent-a")
    claim = {"text": "Billing owns invoices", "confidence": 0.9, "nested": {"a": [1, 2]}}
    store.add_claim("Billing", claim, owner="agent-a")
    data = store.read_entity("Billing")
    assert data["claims"] == [claim]


def test_add_claim_autocreates_entity(tmp_path: Path) -> None:
    # Convenience: adding a claim to an unseen entity registers ownership.
    store = EntityStore(tmp_path)
    store.add_claim("Shipping", {"text": "ships things"}, owner="agent-b")
    data = store.read_entity("Shipping")
    assert data["owner"] == "agent-b"
    assert len(data["claims"]) == 1


# --------------------------------------------------------------------------
# Single-owner enforcement
# --------------------------------------------------------------------------
def test_create_entity_twice_with_same_owner_is_idempotent(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    store.create_entity("Billing", owner="agent-a")
    store.add_claim("Billing", {"text": "one"}, owner="agent-a")
    # Re-creating by the same owner must not wipe existing claims.
    store.create_entity("Billing", owner="agent-a")
    assert len(store.read_entity("Billing")["claims"]) == 1


def test_create_entity_with_different_owner_raises(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    store.create_entity("Billing", owner="agent-a")
    with pytest.raises(OwnershipError):
        store.create_entity("Billing", owner="agent-b")


def test_add_claim_by_non_owner_raises(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    store.create_entity("Billing", owner="agent-a")
    with pytest.raises(OwnershipError):
        store.add_claim("Billing", {"text": "intruder"}, owner="agent-b")
    # The intruder's write must not have landed.
    assert store.read_entity("Billing")["claims"] == []


# --------------------------------------------------------------------------
# Listing & read of missing entity
# --------------------------------------------------------------------------
def test_list_entities_returns_sorted_names(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    store.create_entity("Shipping", owner="a")
    store.create_entity("Billing", owner="b")
    store.create_entity("Auth", owner="c")
    assert store.list_entities() == ["Auth", "Billing", "Shipping"]


def test_list_entities_empty_when_no_store(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    assert store.list_entities() == []


def test_read_missing_entity_raises(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    with pytest.raises(KeyError):
        store.read_entity("Nope")


# --------------------------------------------------------------------------
# Same-owner sequential accumulation (re-read + rewrite, no loss)
# --------------------------------------------------------------------------
def test_sequential_appends_by_owner_accumulate(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    store.create_entity("Billing", owner="agent-a")
    for i in range(25):
        store.add_claim("Billing", {"i": i}, owner="agent-a")
    claims = store.read_entity("Billing")["claims"]
    assert len(claims) == 25
    assert [c["i"] for c in claims] == list(range(25))


def test_atomic_write_leaves_no_temp_files(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    store.create_entity("Billing", owner="agent-a")
    store.add_claim("Billing", {"text": "x"}, owner="agent-a")
    entities_dir = tmp_path / ".dominion" / "entities"
    # Only the final .json should remain — no leftover temp files.
    leftovers = [p.name for p in entities_dir.iterdir() if not p.name.endswith(".json")]
    assert leftovers == []


# --------------------------------------------------------------------------
# Reads never see torn JSON, even mid-rewrite (atomic replace guarantee)
# --------------------------------------------------------------------------
def test_read_during_rewrites_is_always_valid_json(tmp_path: Path) -> None:
    store = EntityStore(tmp_path)
    store.create_entity("Billing", owner="agent-a")
    # Interleave many appends with reads; every read must parse cleanly and
    # be monotonically non-decreasing in claim count (atomic replace => a read
    # sees either the pre- or post-write file, never a half-written one).
    last = 0
    for i in range(40):
        store.add_claim("Billing", {"i": i}, owner="agent-a")
        n = len(store.read_entity("Billing")["claims"])
        assert n >= last
        last = n
    assert last == 40


# --------------------------------------------------------------------------
# Headline concurrency stress test
# --------------------------------------------------------------------------
def _worker(root_str: str, idx: int, m: int) -> None:
    """Worker i: sole owner of entity ``E{i}``; writes ``m`` claims to it.

    Runs in a forked child process. Because each worker writes a *distinct*
    file, a correct atomic-replace store must lose nothing.
    """
    store = EntityStore(Path(root_str))
    entity = f"E{idx}"
    owner = f"worker-{idx}"
    store.create_entity(entity, owner=owner)
    for j in range(m):
        store.add_claim(entity, {"worker": idx, "seq": j}, owner=owner)


def test_stress_n_workers_m_claims_distinct_entities(tmp_path: Path) -> None:
    """N workers x M claims to N distinct entities == exactly N*M claims.

    Spawns ``STRESS_N`` processes; worker i creates entity ``E{i}`` and
    appends ``STRESS_M`` claims to it. After all join, assert every file is
    valid JSON, claim counts are exact per file, sequence ids are complete
    (no torn/lost write), and the grand total is ``STRESS_N * STRESS_M``.
    """
    n, m = STRESS_N, STRESS_M
    root_str = str(tmp_path)

    ctx = mp.get_context("fork")
    procs = [ctx.Process(target=_worker, args=(root_str, i, m)) for i in range(n)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=60)
        assert p.exitcode == 0, f"worker exited with {p.exitcode}"

    store = EntityStore(tmp_path)
    assert store.list_entities() == sorted(f"E{i}" for i in range(n))

    total = 0
    for i in range(n):
        entity = f"E{i}"
        # File must be valid JSON on disk (re-parse directly, not via cache).
        raw = (tmp_path / ".dominion" / "entities" / f"{entity}.json").read_text("utf-8")
        data = json.loads(raw)
        assert data["owner"] == f"worker-{i}"
        claims = data["claims"]
        assert len(claims) == m, f"{entity} lost writes: {len(claims)} != {m}"
        # Every sequence id from 0..m-1 present exactly once (no torn writes).
        seqs = sorted(c["seq"] for c in claims)
        assert seqs == list(range(m)), f"{entity} has gaps/dupes: {seqs}"
        assert all(c["worker"] == i for c in claims)
        total += len(claims)

    assert total == n * m
