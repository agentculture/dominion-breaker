"""Guardrail tests: the ledger is TOPOLOGY-AGNOSTIC.

These tests enforce the project's second load-bearing invariant (spec claims
c19/h6): the ledger must look identical regardless of WHO wrote it, and no
schema field may bake in an ABSOLUTE single-repo path that would block a
future multi-repo index.

Two distinct guardrails live here:

1. **No absolute repo path leaks into the entity ledger.** We create entities
   + cited claims + flows (all with repo-RELATIVE source paths) via the real
   public APIs in a ``tmp_path`` git repo, then read back every
   ``.dominion/entities/*.json`` and assert NO string value anywhere in the
   record is an absolute filesystem path. The per-entity decomposition data
   must be repo-relative so the same ledger can be re-rooted into a multi-repo
   index later.

   NOTE: ``.dominion/snapshot.json``'s ``root`` field is *allowed* to be
   absolute — it is repo-identification metadata, not part of the per-entity
   ledger. This test is scoped to ``entities/*.json`` only.

2. **Identical shape regardless of writer identity.** We produce the SAME
   logical ledger two ways — (a) an "orchestrator" process creating both
   entities, and (b) "independent sessions" using separate ``EntityStore``
   instances — and assert the resulting entity-file JSON structures are
   identical EXCEPT for the ``owner`` identifier. The schema/shape does not
   depend on who wrote it.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from dominion_breaker.ledger.evidence import Evidence
from dominion_breaker.ledger.flows import assert_flow
from dominion_breaker.ledger.store import EntityStore


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _init_git_repo(root: Path) -> None:
    """Initialise a minimal git repo with one commit under *root*."""
    subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(root), "config", "user.email", "test@example.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(root), "config", "user.name", "Test User"],
        check=True,
        capture_output=True,
    )
    (root / "models.py").write_text("class User:\n    pass\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(root), "commit", "-m", "initial"],
        check=True,
        capture_output=True,
    )


def _iter_strings(obj: Any) -> list[str]:
    """Recursively yield every string value in a nested JSON structure.

    Keys are inspected too (a leaked absolute path could in principle appear as
    a key), so we collect strings from both keys and values.
    """
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                out.append(k)
            out.extend(_iter_strings(v))
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            out.extend(_iter_strings(item))
    return out


def _entity_files(root: Path) -> list[Path]:
    """Return every ``.dominion/entities/*.json`` file under *root*, sorted."""
    entities_dir = root / ".dominion" / "entities"
    if not entities_dir.is_dir():
        return []
    return sorted(entities_dir.glob("*.json"))


def _strip_owner(record: dict[str, Any]) -> dict[str, Any]:
    """Return a deep copy of *record* with every writer-identity field removed.

    The top-level ``owner`` field is the only sanctioned place an entity record
    names its writer; we drop it (and, defensively, any nested ``owner`` key)
    so the remaining structure can be compared across writer topologies.
    """
    cleaned = json.loads(json.dumps(record))  # deep copy via round-trip

    def _scrub(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: _scrub(v) for k, v in node.items() if k != "owner"}
        if isinstance(node, list):
            return [_scrub(item) for item in node]
        return node

    return _scrub(cleaned)


def _build_ledger_one_process(root: Path, head: str) -> None:
    """ "Orchestrator" topology: a single process creates BOTH entities.

    Two distinct owners are used, identical cited claims (repo-relative source
    paths) are added, and an identical flow is asserted from each side.
    """
    store = EntityStore(root)
    store.create_entity("E1", owner="orchestrator-sub-a")
    store.create_entity("E2", owner="orchestrator-sub-b")
    _populate(store, head, owner_e1="orchestrator-sub-a", owner_e2="orchestrator-sub-b")


def _build_ledger_independent_sessions(root: Path, head: str) -> None:
    """ "Independent sessions" topology: a SEPARATE EntityStore per entity.

    Mirrors two agents running in separate sessions, each constructing its own
    store object against the same root and writing only its own entity.
    """
    store_a = EntityStore(root)
    store_a.create_entity("E1", owner="session-alice")
    store_b = EntityStore(root)  # fresh object — independent "session"
    store_b.create_entity("E2", owner="session-bob")
    _populate(store_a, head, owner_e1="session-alice", store_e2=store_b, owner_e2="session-bob")


def _populate(
    store: EntityStore,
    head: str,
    *,
    owner_e1: str,
    owner_e2: str,
    store_e2: EntityStore | None = None,
) -> None:
    """Add identical claims + flows to E1/E2 via the given store(s).

    The same logical content is written regardless of topology; only the
    ``owner`` strings differ. ``store_e2`` lets the independent-sessions caller
    route E2's writes through a separate store object.
    """
    s2 = store_e2 if store_e2 is not None else store

    ev1 = Evidence(
        source_path="models.py",
        commit=head,
        commit_date="2026-05-26",
        lines="1-1",
        confidence="high",
        reason="E1 owns user model",
    )
    ev2 = Evidence(
        source_path="models.py",
        commit=head,
        commit_date="2026-05-26",
        lines="1-1",
        confidence="medium",
        reason="E2 owns account model",
    )
    store.add_claim("E1", {"text": "E1 boundary claim", "evidence": ev1.to_dict()}, owner=owner_e1)
    s2.add_claim("E2", {"text": "E2 boundary claim", "evidence": ev2.to_dict()}, owner=owner_e2)

    # Identical flow asserted from each side (E1 asserts, E2 corroborates).
    assert_flow(store, "E1", "E2", "dependency", owner=owner_e1)
    assert_flow(s2, "E1", "E2", "dependency", owner=owner_e2, stance="corroborate")


# ---------------------------------------------------------------------------
# Guardrail 1: no absolute repo path leaks into the entity ledger.
# ---------------------------------------------------------------------------


class TestNoAbsolutePathLeak:
    def test_entity_files_contain_no_absolute_paths(self, tmp_path: Path) -> None:
        """No string in any entity file is an absolute filesystem path.

        We populate the ledger with strictly repo-RELATIVE source paths, then
        scan every string in every ``entities/*.json`` record. A leak is any
        string that is an absolute path (``startswith('/')``) OR that contains
        the tmp-repo root — either would bind the ledger to one machine's
        layout and break a future multi-repo index.
        """
        _init_git_repo(tmp_path)
        head = subprocess.run(
            ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        _build_ledger_one_process(tmp_path, head)

        entity_files = _entity_files(tmp_path)
        assert entity_files, "expected at least one entity file to have been written"

        repo_root_str = str(tmp_path.resolve())
        leaks: list[str] = []
        for ef in entity_files:
            record = json.loads(ef.read_text(encoding="utf-8"))
            for value in _iter_strings(record):
                # An absolute POSIX path, or any string carrying the tmp root.
                if value.startswith("/") or repo_root_str in value:
                    leaks.append(f"{ef.name}: {value!r}")

        assert not leaks, (
            "entity ledger files must contain only repo-RELATIVE paths so the "
            "ledger is topology-agnostic and re-rootable into a multi-repo "
            "index; found absolute / root-bound strings:\n  "
            + "\n  ".join(leaks)
        )

    def test_source_paths_are_relative_as_written(self, tmp_path: Path) -> None:
        """The source_path we wrote (relative) round-trips unchanged.

        Confirms the store/evidence layer does not silently absolutize the
        source path on write.
        """
        _init_git_repo(tmp_path)
        head = subprocess.run(
            ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        store = EntityStore(tmp_path)
        ev = Evidence(
            source_path="models.py",
            commit=head,
            commit_date="2026-05-26",
            confidence="high",
        )
        store.add_claim("E1", {"text": "c", "evidence": ev.to_dict()}, owner="o")

        record = store.read_entity("E1")
        stored_source = record["claims"][0]["evidence"]["source_path"]
        assert stored_source == "models.py"
        assert not stored_source.startswith("/")


# ---------------------------------------------------------------------------
# Guardrail 2: identical shape regardless of writer identity.
# ---------------------------------------------------------------------------


class TestWriterIdentityAgnostic:
    def test_orchestrator_and_independent_sessions_produce_same_shape(
        self, tmp_path: Path
    ) -> None:
        """The same logical ledger, written two ways, has identical structure.

        We build the ledger once under an "orchestrator" repo and once under an
        "independent sessions" repo, strip the ``owner`` (writer-identity)
        field from every record, and assert the remaining JSON structures are
        byte-for-byte identical. The schema/shape must not depend on who wrote
        it.
        """
        orch = tmp_path / "orchestrator"
        indep = tmp_path / "independent"
        orch.mkdir()
        indep.mkdir()

        _init_git_repo(orch)
        _init_git_repo(indep)

        # Use a FIXED commit string for both so the only legitimate difference
        # between the two ledgers is the owner field (different repos would
        # otherwise have different HEAD shas). The evidence module accepts the
        # commit verbatim, so this keeps the comparison about *shape*.
        head = "0" * 40

        _build_ledger_one_process(orch, head)
        _build_ledger_independent_sessions(indep, head)

        orch_files = {p.name: json.loads(p.read_text()) for p in _entity_files(orch)}
        indep_files = {p.name: json.loads(p.read_text()) for p in _entity_files(indep)}

        # Same set of entity files produced by both topologies.
        assert set(orch_files) == set(indep_files) == {"E1.json", "E2.json"}

        for name in sorted(orch_files):
            orch_shape = _strip_owner(orch_files[name])
            indep_shape = _strip_owner(indep_files[name])
            assert orch_shape == indep_shape, (
                f"entity file {name} differs in SHAPE (beyond the owner field) "
                f"between orchestrator and independent-session topologies:\n"
                f"  orchestrator: {json.dumps(orch_shape, sort_keys=True)}\n"
                f"  independent : {json.dumps(indep_shape, sort_keys=True)}"
            )

    def test_only_owner_differs_between_topologies(self, tmp_path: Path) -> None:
        """The owner field is genuinely the ONLY field that differs.

        Guards against the previous test passing vacuously (e.g. if owners
        happened to match): we assert the raw (un-stripped) records DO differ,
        and that the difference is confined to the owner.
        """
        orch = tmp_path / "orchestrator"
        indep = tmp_path / "independent"
        orch.mkdir()
        indep.mkdir()
        _init_git_repo(orch)
        _init_git_repo(indep)
        head = "0" * 40
        _build_ledger_one_process(orch, head)
        _build_ledger_independent_sessions(indep, head)

        orch_files = {p.name: json.loads(p.read_text()) for p in _entity_files(orch)}
        indep_files = {p.name: json.loads(p.read_text()) for p in _entity_files(indep)}

        for name in sorted(orch_files):
            orch_raw = orch_files[name]
            indep_raw = indep_files[name]
            # Raw records differ (owners are intentionally distinct strings)...
            assert orch_raw["owner"] != indep_raw["owner"]
            # ...but once owner is normalised they are identical.
            assert _strip_owner(orch_raw) == _strip_owner(indep_raw)

    def test_independent_sessions_match_within_a_single_repo(
        self, tmp_path: Path
    ) -> None:
        """Two fresh EntityStore objects writing the same content agree on shape.

        A tighter restatement of the invariant inside ONE repo: separate store
        instances (separate "sessions") writing E1 vs E2 yield records whose
        non-owner shape is identical to each other's analogous fields.
        """
        _init_git_repo(tmp_path)
        head = "0" * 40
        _build_ledger_independent_sessions(tmp_path, head)

        e1 = json.loads((tmp_path / ".dominion" / "entities" / "E1.json").read_text())
        e2 = json.loads((tmp_path / ".dominion" / "entities" / "E2.json").read_text())

        # Both records share the same top-level key set (schema shape).
        assert set(e1.keys()) == set(e2.keys())
        # Neither leaks an absolute path.
        for record in (e1, e2):
            for value in _iter_strings(record):
                assert not value.startswith("/"), f"absolute path leaked: {value!r}"
