"""Tests for dominion_breaker.repo.snapshot — TDD for task t1."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from dominion_breaker.cli._errors import EXIT_ENV_ERROR, CliError
from dominion_breaker.repo.snapshot import RepoSnapshot, snapshot


# ---------------------------------------------------------------------------
# Fixture: a minimal git repo with one commit
# ---------------------------------------------------------------------------


@pytest.fixture()
def git_repo(tmp_path: Path) -> Path:
    """Create a temp directory with a git repo + one commit and return its root."""
    # Init bare-minimum git repo
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.email", "test@example.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.name", "Test User"],
        check=True,
        capture_output=True,
    )
    # Create a file and commit
    (tmp_path / "hello.txt").write_text("hello\n")
    subprocess.run(
        ["git", "-C", str(tmp_path), "add", "hello.txt"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "commit", "-m", "initial commit"],
        check=True,
        capture_output=True,
    )
    return tmp_path


# ---------------------------------------------------------------------------
# Happy-path tests
# ---------------------------------------------------------------------------


def test_snapshot_returns_repo_snapshot_instance(git_repo: Path) -> None:
    """snapshot() returns a RepoSnapshot dataclass."""
    result = snapshot(git_repo)
    assert isinstance(result, RepoSnapshot)


def test_snapshot_sha_is_40_hex_chars(git_repo: Path) -> None:
    """HEAD sha is a 40-character hexadecimal string."""
    result = snapshot(git_repo)
    assert len(result.sha) == 40
    assert all(c in "0123456789abcdef" for c in result.sha)


def test_snapshot_commit_date_is_iso8601(git_repo: Path) -> None:
    """commit_date is an ISO-8601 string (contains T and timezone offset)."""
    result = snapshot(git_repo)
    # ISO-8601 format from git: e.g. 2026-05-26T14:30:00+03:00
    assert "T" in result.commit_date
    # Must have at least YYYY-MM-DD portion
    parts = result.commit_date.split("T")
    assert len(parts) == 2
    date_part = parts[0]
    assert len(date_part) == 10  # YYYY-MM-DD
    assert date_part[4] == "-"
    assert date_part[7] == "-"


def test_snapshot_branch_is_string(git_repo: Path) -> None:
    """branch is a non-empty string."""
    result = snapshot(git_repo)
    assert isinstance(result.branch, str)
    assert result.branch  # non-empty


def test_snapshot_root_is_absolute_path(git_repo: Path) -> None:
    """root is an absolute path pointing to the repo root."""
    result = snapshot(git_repo)
    root = Path(result.root)
    assert root.is_absolute()
    assert root.exists()


def test_snapshot_root_matches_expected(git_repo: Path) -> None:
    """root resolves to the same directory as the fixture tmp repo."""
    result = snapshot(git_repo)
    assert Path(result.root).resolve() == git_repo.resolve()


def test_snapshot_writes_json_file(git_repo: Path) -> None:
    """snapshot() writes .dominion/snapshot.json under the repo root."""
    result = snapshot(git_repo)
    json_path = git_repo / ".dominion" / "snapshot.json"
    assert json_path.exists(), f".dominion/snapshot.json not found under {git_repo}"
    data = json.loads(json_path.read_text())
    assert "sha" in data
    assert "commit_date" in data
    assert "branch" in data
    assert "root" in data


def test_snapshot_json_matches_returned_value(git_repo: Path) -> None:
    """The JSON file content matches the returned RepoSnapshot fields."""
    result = snapshot(git_repo)
    json_path = git_repo / ".dominion" / "snapshot.json"
    data = json.loads(json_path.read_text())
    assert data["sha"] == result.sha
    assert data["commit_date"] == result.commit_date
    assert data["branch"] == result.branch
    assert data["root"] == result.root


def test_snapshot_to_dict_roundtrip(git_repo: Path) -> None:
    """RepoSnapshot.to_dict() returns a plain dict with the same four fields."""
    result = snapshot(git_repo)
    d = result.to_dict()
    assert isinstance(d, dict)
    assert set(d.keys()) == {"sha", "commit_date", "branch", "root"}
    assert d["sha"] == result.sha
    assert d["commit_date"] == result.commit_date
    assert d["branch"] == result.branch
    assert d["root"] == result.root


def test_snapshot_creates_dominion_dir(git_repo: Path) -> None:
    """.dominion/ directory is created if it does not exist."""
    dominion_dir = git_repo / ".dominion"
    assert not dominion_dir.exists()  # fixture does not pre-create it
    snapshot(git_repo)
    assert dominion_dir.is_dir()


def test_snapshot_called_with_subdir_resolves_root(git_repo: Path) -> None:
    """Calling snapshot() from a subdirectory still resolves the repo root."""
    subdir = git_repo / "subdir"
    subdir.mkdir()
    result = snapshot(subdir)
    # root should still be the git repo top-level, not the subdir
    assert Path(result.root).resolve() == git_repo.resolve()


# ---------------------------------------------------------------------------
# Error path: non-git directory
# ---------------------------------------------------------------------------


def test_snapshot_non_git_raises_cli_error(tmp_path: Path) -> None:
    """snapshot() raises CliError with code EXIT_ENV_ERROR in a non-git dir."""
    with pytest.raises(CliError) as exc_info:
        snapshot(tmp_path)
    assert exc_info.value.code == EXIT_ENV_ERROR


def test_snapshot_non_git_error_has_message(tmp_path: Path) -> None:
    """The CliError for a non-git directory carries a non-empty message."""
    with pytest.raises(CliError) as exc_info:
        snapshot(tmp_path)
    assert exc_info.value.message


def test_snapshot_non_git_error_has_remediation(tmp_path: Path) -> None:
    """The CliError for a non-git directory carries a remediation hint."""
    with pytest.raises(CliError) as exc_info:
        snapshot(tmp_path)
    assert exc_info.value.remediation
