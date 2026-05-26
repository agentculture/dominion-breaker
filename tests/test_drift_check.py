"""Tests for dominion_breaker.drift.check — TDD for task t6.

These tests build REAL git repositories in ``tmp_path`` (via subprocess git)
with KNOWN edits, then assert that :func:`drift_check` classifies a cited line
range against a newer commit purely from git — never an LLM, never the network.

One scenario per classification:
  * (a) untouched between A and B          => UNCHANGED
  * (b) the cited lines themselves edited   => CHANGED
  * (c) lines inserted ABOVE the cited block => MOVED (same text, new position)
  * (d) ``git rm`` the file + commit         => DELETED
  * (e) the anchor text appears twice at B   => NEEDS_REVALIDATION (ambiguous)
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from dominion_breaker.drift.check import DriftResult, DriftStatus, drift_check
from dominion_breaker.ledger.evidence import Evidence

# ---------------------------------------------------------------------------
# Git helpers (subprocess only — no LLM, no network)
# ---------------------------------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    """Run ``git *args`` under *repo* and return stripped stdout."""
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _init_repo(repo: Path) -> None:
    """Initialise a git repo with a configured identity (deterministic)."""
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")


def _commit(repo: Path, message: str) -> str:
    """Stage everything, commit with *message*, return the new commit sha."""
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


# The original file content captured at commit A. The cited claim points at
# lines 3-5 (the BODY block), 1-indexed and inclusive.
ORIGINAL = (
    "line one\n"  # 1
    "line two\n"  # 2
    "def body():\n"  # 3  <- cited
    "    return 42\n"  # 4  <- cited
    "    # end body\n"  # 5  <- cited
    "line six\n"  # 6
    "line seven\n"  # 7
)
CITED_LINES = "3-5"
ANCHOR_TEXT = "def body():\n    return 42\n    # end body\n"


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """A git repo whose first commit (A) holds :data:`ORIGINAL` in ``src.py``."""
    _init_repo(tmp_path)
    (tmp_path / "src.py").write_text(ORIGINAL)
    _commit(tmp_path, "A: initial")
    return tmp_path


def _commit_a(repo: Path) -> str:
    """Return the sha of the first (and at fixture time, only) commit."""
    return _git(repo, "rev-parse", "HEAD")


# ---------------------------------------------------------------------------
# (a) UNCHANGED — touch an UNRELATED file, leave the cited block alone
# ---------------------------------------------------------------------------


def test_unchanged_when_cited_lines_untouched(repo: Path) -> None:
    """Same line range at B equals the anchor text => UNCHANGED."""
    commit_a = _commit_a(repo)
    # Edit an unrelated file so B differs from A but src.py is byte-identical.
    (repo / "other.txt").write_text("noise\n")
    commit_b = _commit(repo, "B: unrelated edit")

    result = drift_check(repo, "src.py", commit_a, CITED_LINES, commit_b)

    assert result.status is DriftStatus.UNCHANGED


# ---------------------------------------------------------------------------
# (b) CHANGED — rewrite the cited lines themselves
# ---------------------------------------------------------------------------


def test_changed_when_cited_lines_edited(repo: Path) -> None:
    """Editing the cited block so the anchor text vanishes => CHANGED."""
    commit_a = _commit_a(repo)
    edited = (
        "line one\n"
        "line two\n"
        "def body():\n"
        "    return 99\n"  # changed value -> anchor text gone
        "    # body finished\n"  # changed comment
        "line six\n"
        "line seven\n"
    )
    (repo / "src.py").write_text(edited)
    commit_b = _commit(repo, "B: rewrite body")

    result = drift_check(repo, "src.py", commit_a, CITED_LINES, commit_b)

    assert result.status is DriftStatus.CHANGED


# ---------------------------------------------------------------------------
# (c) MOVED — insert lines ABOVE the cited block; text shifts down verbatim
# ---------------------------------------------------------------------------


def test_moved_when_lines_inserted_above(repo: Path) -> None:
    """Anchor text intact but at NEW line numbers => MOVED, with new range."""
    commit_a = _commit_a(repo)
    shifted = (
        "brand new top\n"  # inserted
        "second new top\n"  # inserted
        "line one\n"  # 3
        "line two\n"  # 4
        "def body():\n"  # 5  <- anchor now here
        "    return 42\n"  # 6
        "    # end body\n"  # 7
        "line six\n"
        "line seven\n"
    )
    (repo / "src.py").write_text(shifted)
    commit_b = _commit(repo, "B: insert two lines above")

    result = drift_check(repo, "src.py", commit_a, CITED_LINES, commit_b)

    assert result.status is DriftStatus.MOVED
    # The block moved down by exactly two lines: 3-5 -> 5-7.
    assert result.new_lines == "5-7"


# ---------------------------------------------------------------------------
# (d) DELETED — git rm the file and commit
# ---------------------------------------------------------------------------


def test_deleted_when_file_removed(repo: Path) -> None:
    """Path absent at B (git show fails) => DELETED."""
    commit_a = _commit_a(repo)
    _git(repo, "rm", "src.py")
    commit_b = _commit(repo, "B: delete src.py")

    result = drift_check(repo, "src.py", commit_a, CITED_LINES, commit_b)

    assert result.status is DriftStatus.DELETED


# ---------------------------------------------------------------------------
# (e) NEEDS_REVALIDATION — anchor text occurs more than once at B (ambiguous)
# ---------------------------------------------------------------------------


def test_needs_revalidation_when_anchor_is_ambiguous(repo: Path) -> None:
    """Anchor text duplicated at B (not at original lines) => NEEDS_REVALIDATION."""
    commit_a = _commit_a(repo)
    duplicated = (
        "preface line\n"  # 1 (shifts original block off its lines)
        "line one\n"  # 2
        "line two\n"  # 3
        "def body():\n"  # 4  <- copy #1
        "    return 42\n"  # 5
        "    # end body\n"  # 6
        "line six\n"  # 7
        "line seven\n"  # 8
        "def body():\n"  # 9  <- copy #2 (verbatim duplicate)
        "    return 42\n"  # 10
        "    # end body\n"  # 11
    )
    (repo / "src.py").write_text(duplicated)
    commit_b = _commit(repo, "B: duplicate the body block")

    result = drift_check(repo, "src.py", commit_a, CITED_LINES, commit_b)

    assert result.status is DriftStatus.NEEDS_REVALIDATION


# ---------------------------------------------------------------------------
# Result shape / API contract
# ---------------------------------------------------------------------------


def test_returns_drift_result_instance(repo: Path) -> None:
    """drift_check returns a DriftResult dataclass."""
    commit_a = _commit_a(repo)
    (repo / "other.txt").write_text("noise\n")  # change so the commit is non-empty
    commit_b = _commit(repo, "B: unrelated edit")
    result = drift_check(repo, "src.py", commit_a, CITED_LINES, commit_b)
    assert isinstance(result, DriftResult)
    assert isinstance(result.status, DriftStatus)


def test_drift_status_has_all_five_values() -> None:
    """The enum exposes the four required statuses plus needs-revalidation."""
    names = {m.name for m in DriftStatus}
    assert {"UNCHANGED", "MOVED", "CHANGED", "DELETED", "NEEDS_REVALIDATION"} <= names


def test_unchanged_result_carries_original_lines(repo: Path) -> None:
    """For UNCHANGED, new_lines equals the cited range (it did not move)."""
    commit_a = _commit_a(repo)
    (repo / "other.txt").write_text("noise\n")
    commit_b = _commit(repo, "B: unrelated edit")
    result = drift_check(repo, "src.py", commit_a, CITED_LINES, commit_b)
    assert result.new_lines == CITED_LINES


def test_accepts_evidence_record(repo: Path) -> None:
    """drift_check_evidence consumes an Evidence record and uses its fields."""
    from dominion_breaker.drift.check import drift_check_evidence

    commit_a = _commit_a(repo)
    (repo / "other.txt").write_text("noise\n")
    commit_b = _commit(repo, "B: unrelated edit")

    ev = Evidence(
        source_path="src.py",
        commit=commit_a,
        commit_date="2026-05-27",
        lines=CITED_LINES,
        confidence="high",
    )
    result = drift_check_evidence(repo, ev, commit_b)
    assert result.status is DriftStatus.UNCHANGED


# ---------------------------------------------------------------------------
# Whole-file claim (empty lines range) — degenerate but supported
# ---------------------------------------------------------------------------


def test_whole_file_claim_unchanged(repo: Path) -> None:
    """An empty lines range means the whole file is the anchor."""
    commit_a = _commit_a(repo)
    (repo / "other.txt").write_text("noise\n")
    commit_b = _commit(repo, "B: unrelated edit")
    result = drift_check(repo, "src.py", commit_a, "", commit_b)
    assert result.status is DriftStatus.UNCHANGED


def test_whole_file_claim_changed(repo: Path) -> None:
    """If the whole file changes, a whole-file claim is CHANGED."""
    commit_a = _commit_a(repo)
    (repo / "src.py").write_text("totally different\n")
    commit_b = _commit(repo, "B: rewrite whole file")
    result = drift_check(repo, "src.py", commit_a, "", commit_b)
    assert result.status is DriftStatus.CHANGED
