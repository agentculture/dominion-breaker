"""Regression tests for the Qodo review fixes on PR #2.

Each test pins one fixed finding so it cannot silently regress:

- #7 entity-name path traversal (store + lease)
- #9 first-write / same-entity append race (the directory write-lock)
- #11 corrupt lease file is surfaced, not crashed on
- #8 a bad drift-check commit errors instead of masquerading as DELETED
- #1 ``scan`` persists ``.dominion/entities.json``
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import subprocess
from pathlib import Path

import pytest

from dominion_breaker.drift.check import DriftError, drift_check
from dominion_breaker.ledger.lease import LeaseError, LeaseManager
from dominion_breaker.ledger.store import EntityStore


# --------------------------------------------------------------------------
# #7 — entity-name path traversal
# --------------------------------------------------------------------------
@pytest.mark.parametrize("bad", ["../evil", "a/b", "..", "x/../y", "/abs", "a\\b", "", "."])
def test_store_rejects_traversal_names(tmp_path: Path, bad: str) -> None:
    store = EntityStore(tmp_path)
    with pytest.raises(ValueError):
        store.create_entity(bad, owner="a")


@pytest.mark.parametrize("bad", ["../evil", "a/b", "..", "/abs"])
def test_lease_rejects_traversal_names(tmp_path: Path, bad: str) -> None:
    lm = LeaseManager(tmp_path)
    with pytest.raises(ValueError):
        lm.claim(bad, "a")


def test_valid_dotted_name_still_accepted(tmp_path: Path) -> None:
    """A legitimate dotted name (e.g. 'domain.Order') must NOT be rejected."""
    store = EntityStore(tmp_path)
    store.create_entity("domain.Order", owner="a")
    assert "domain.Order" in store.list_entities()


# --------------------------------------------------------------------------
# #9 — same-entity concurrent appends lose no claims (the write-lock)
# --------------------------------------------------------------------------
def _append_worker(root: str, entity: str, owner: str, count: int) -> None:
    store = EntityStore(Path(root))
    for i in range(count):
        store.add_claim(entity, {"i": i}, owner=owner)


def test_concurrent_same_entity_appends_no_loss(tmp_path: Path) -> None:
    workers, per = 8, 25
    store = EntityStore(tmp_path)
    store.create_entity("Hot", owner="a")
    ctx = mp.get_context("fork")
    procs = [
        ctx.Process(target=_append_worker, args=(str(tmp_path), "Hot", "a", per))
        for _ in range(workers)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join()
        assert p.exitcode == 0
    claims = store.read_entity("Hot")["claims"]
    assert len(claims) == workers * per, "the write-lock must not lose appends"


# --------------------------------------------------------------------------
# #11 — corrupt lease file surfaces as LeaseError, not a raw crash
# --------------------------------------------------------------------------
def test_corrupt_lease_raises_leaseerror(tmp_path: Path) -> None:
    lm = LeaseManager(tmp_path)
    lm.claim("Order", "a")
    lease_file = tmp_path / ".dominion" / "leases" / "Order.lease"
    lease_file.write_text("{ not valid json", encoding="utf-8")
    with pytest.raises(LeaseError):
        lm.claim("Order", "b")


# --------------------------------------------------------------------------
# #8 — a bad --to commit is a DriftError, never a silent DELETED
# --------------------------------------------------------------------------
def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_drift_check_bad_commit_raises(tmp_path: Path) -> None:
    _git(["init"], tmp_path)
    _git(["config", "user.email", "t@e.com"], tmp_path)
    _git(["config", "user.name", "t"], tmp_path)
    (tmp_path / "f.py").write_text("a\nb\nc\n")
    _git(["add", "-A"], tmp_path)
    _git(["commit", "-m", "init"], tmp_path)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=tmp_path, capture_output=True, text=True, check=True
    ).stdout.strip()
    with pytest.raises(DriftError):
        drift_check(tmp_path, "f.py", head, "1-2", "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef")


# --------------------------------------------------------------------------
# #1 — scan persists .dominion/entities.json
# --------------------------------------------------------------------------
def test_scan_writes_entities_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dominion_breaker.cli._commands import scan as scan_cmd

    _git(["init"], tmp_path)
    _git(["config", "user.email", "t@e.com"], tmp_path)
    _git(["config", "user.name", "t"], tmp_path)
    pkg = tmp_path / "billing"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "models.py").write_text("class Invoice:\n    pass\n")
    _git(["add", "-A"], tmp_path)
    _git(["commit", "-m", "init"], tmp_path)

    monkeypatch.chdir(tmp_path)
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers()
    scan_cmd.register(sub)
    args = parser.parse_args(["scan", "."])
    assert args.func(args) == 0

    entities_json = tmp_path / ".dominion" / "entities.json"
    assert entities_json.is_file()
    data = json.loads(entities_json.read_text())
    assert "snapshot" in data and "candidates" in data
    names = {c["name"] for c in data["candidates"]}
    assert "Invoice" in names
