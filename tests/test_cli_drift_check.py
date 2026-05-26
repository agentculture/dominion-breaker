"""Tests for the drift-check CLI verb."""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from dominion_breaker.cli._commands import drift_check as _drift_check_module
from dominion_breaker.ledger.evidence import Evidence
from dominion_breaker.ledger.store import EntityStore


@pytest.fixture
def temp_git_repo() -> Path:
    """Create a temporary git repository with initial commit and a file."""
    with tempfile.TemporaryDirectory() as tmpdir:
        repo = Path(tmpdir)
        # Initialize git repo
        subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Test User"],
            cwd=repo,
            check=True,
            capture_output=True,
        )

        # Create initial file with some content
        test_file = repo / "example.py"
        test_file.write_text(
            "# This is line 1\n"
            "def function_a():\n"
            "    pass\n"
            "# This is line 4\n"
            "def function_b():\n"
            "    pass\n",
            encoding="utf-8",
        )

        # First commit
        subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "initial"],
            cwd=repo,
            check=True,
            capture_output=True,
        )

        # Get commit hash
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        )
        commit_a = result.stdout.strip()

        yield repo, commit_a

        # Note: tmpdir is cleaned up automatically


@pytest.fixture
def repo_with_unchanged_claim(temp_git_repo):
    """Set up a repo with commit A, a stored claim, and commit B (unchanged)."""
    repo, commit_a = temp_git_repo

    # Store a claim citing lines 2-3 in commit A
    store = EntityStore(repo)
    store.create_entity("TestEntity", "test-agent")

    evidence = Evidence(
        source_path="example.py",
        commit=commit_a,
        commit_date="2026-05-27",
        lines="2-3",
        confidence="high",
        reason="Test claim",
    )
    claim = {"evidence": evidence.to_dict(), "statement": "function_a exists"}
    store.add_claim("TestEntity", claim, "test-agent")

    # Create commit B with the same file (no change)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "--allow-empty", "-m", "commit-b"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    commit_b = result.stdout.strip()

    return repo, commit_a, commit_b


@pytest.fixture
def repo_with_changed_claim(temp_git_repo):
    """Set up a repo with commit A, a stored claim, and commit B (changed)."""
    repo, commit_a = temp_git_repo

    # Store a claim citing lines 2-3 in commit A
    store = EntityStore(repo)
    store.create_entity("TestEntity", "test-agent")

    evidence = Evidence(
        source_path="example.py",
        commit=commit_a,
        commit_date="2026-05-27",
        lines="2-3",
        confidence="high",
        reason="Test claim",
    )
    claim = {"evidence": evidence.to_dict(), "statement": "function_a exists"}
    store.add_claim("TestEntity", claim, "test-agent")

    # Modify the file
    test_file = repo / "example.py"
    test_file.write_text(
        "# This is line 1\n"
        "def function_a_renamed():\n"
        "    pass\n"
        "# This is line 4\n"
        "def function_b():\n"
        "    pass\n",
        encoding="utf-8",
    )

    # Create commit B
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "modify-function"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    commit_b = result.stdout.strip()

    return repo, commit_a, commit_b


@pytest.fixture
def repo_with_moved_claim(temp_git_repo):
    """Set up a repo with commit A, a stored claim, and commit B (moved)."""
    repo, commit_a = temp_git_repo

    # Store a claim citing lines 2-3 in commit A
    store = EntityStore(repo)
    store.create_entity("TestEntity", "test-agent")

    evidence = Evidence(
        source_path="example.py",
        commit=commit_a,
        commit_date="2026-05-27",
        lines="2-3",
        confidence="high",
        reason="Test claim",
    )
    claim = {"evidence": evidence.to_dict(), "statement": "function_a exists"}
    store.add_claim("TestEntity", claim, "test-agent")

    # Modify the file to move the function down
    test_file = repo / "example.py"
    test_file.write_text(
        "# Comment\n"
        "# Comment\n"
        "def function_a():\n"
        "    pass\n"
        "# This is line 5\n"
        "def function_b():\n"
        "    pass\n",
        encoding="utf-8",
    )

    # Create commit B
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "move-function"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    commit_b = result.stdout.strip()

    return repo, commit_a, commit_b


# --- Text mode tests -------------------------------------------------------


def test_drift_check_unchanged(repo_with_unchanged_claim, capsys, monkeypatch):
    """Test drift-check with unchanged claim (exit 0, prints 'unchanged')."""
    repo, commit_a, commit_b = repo_with_unchanged_claim
    monkeypatch.chdir(repo)

    # Build args manually
    args = argparse.Namespace(
        from_commit=commit_a,
        to_commit=commit_b,
        json=False,
    )

    rc = _drift_check_module.cmd_drift_check(args)
    assert rc == 0

    out = capsys.readouterr().out
    assert "unchanged" in out
    assert "example.py" in out


def test_drift_check_changed(repo_with_changed_claim, capsys, monkeypatch):
    """Test drift-check with changed claim (exit non-zero, prints 'changed')."""
    repo, commit_a, commit_b = repo_with_changed_claim
    monkeypatch.chdir(repo)

    args = argparse.Namespace(
        from_commit=commit_a,
        to_commit=commit_b,
        json=False,
    )

    rc = _drift_check_module.cmd_drift_check(args)
    assert rc != 0

    out = capsys.readouterr().out
    assert "changed" in out
    assert "example.py" in out


def test_drift_check_moved(repo_with_moved_claim, capsys, monkeypatch):
    """Test drift-check with moved claim (exit non-zero, prints 'moved')."""
    repo, commit_a, commit_b = repo_with_moved_claim
    monkeypatch.chdir(repo)

    args = argparse.Namespace(
        from_commit=commit_a,
        to_commit=commit_b,
        json=False,
    )

    rc = _drift_check_module.cmd_drift_check(args)
    assert rc != 0

    out = capsys.readouterr().out
    assert "moved" in out
    assert "example.py" in out


# --- JSON mode tests -------------------------------------------------------


def test_drift_check_unchanged_json(repo_with_unchanged_claim, capsys, monkeypatch):
    """Test drift-check --json with unchanged claim."""
    repo, commit_a, commit_b = repo_with_unchanged_claim
    monkeypatch.chdir(repo)

    args = argparse.Namespace(
        from_commit=commit_a,
        to_commit=commit_b,
        json=True,
    )

    rc = _drift_check_module.cmd_drift_check(args)
    assert rc == 0

    out = capsys.readouterr().out
    results = [json.loads(line) for line in out.strip().split("\n") if line]

    assert results
    for result in results:
        assert "status" in result
        assert "source_path" in result
        assert "commit_a" in result
        assert "commit_b" in result
        assert "lines" in result


def test_drift_check_multiple_claims(repo_with_unchanged_claim, capsys, monkeypatch):
    """Test drift-check with multiple claims (one unchanged, one changed)."""
    repo, commit_a, commit_b = repo_with_unchanged_claim
    monkeypatch.chdir(repo)

    # Add another claim that will change
    store = EntityStore(repo)
    evidence2 = Evidence(
        source_path="example.py",
        commit=commit_a,
        commit_date="2026-05-27",
        lines="5-6",
        confidence="high",
        reason="function_b exists",
    )
    claim2 = {"evidence": evidence2.to_dict(), "statement": "function_b exists"}
    store.add_claim("TestEntity", claim2, "test-agent")

    # Modify only function_b
    test_file = repo / "example.py"
    test_file.write_text(
        "# This is line 1\n"
        "def function_a():\n"
        "    pass\n"
        "# This is line 4\n"
        "def function_b_modified():\n"
        "    pass\n",
        encoding="utf-8",
    )

    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "modify-function-b"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    commit_c = result.stdout.strip()

    args = argparse.Namespace(
        from_commit=commit_a,
        to_commit=commit_c,
        json=False,
    )

    rc = _drift_check_module.cmd_drift_check(args)
    # Exit non-zero because at least one claim changed
    assert rc != 0

    out = capsys.readouterr().out
    # Should have one "unchanged" and one "changed"
    assert "unchanged" in out
    assert "changed" in out


# --- No claims test -------------------------------------------------------


def test_drift_check_no_claims(temp_git_repo, capsys, monkeypatch):
    """Test drift-check with no stored claims (exit 0)."""
    repo, commit_a = temp_git_repo
    monkeypatch.chdir(repo)

    # Commit second time to get commit_b
    subprocess.run(
        ["git", "commit", "--allow-empty", "-m", "commit-b"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    commit_b = result.stdout.strip()

    args = argparse.Namespace(
        from_commit=commit_a,
        to_commit=commit_b,
        json=False,
    )

    rc = _drift_check_module.cmd_drift_check(args)
    assert rc == 0

    out = capsys.readouterr().out
    # No claims, so output should be empty or minimal
    assert out.strip() == "" or out.strip() == "[]"


# --- Error handling tests -------------------------------------------------------


def test_drift_check_missing_to_flag(temp_git_repo, capsys, monkeypatch):
    """Test that --to is required (via direct handler)."""
    repo, commit_a = temp_git_repo
    monkeypatch.chdir(repo)

    # When to_commit is missing, the handler receives None for to_commit
    args = argparse.Namespace(
        from_commit=commit_a,
        to_commit=None,
        json=False,
    )

    # Should raise CliError when to_commit is None
    from dominion_breaker.cli._errors import CliError
    with pytest.raises(CliError):
        _drift_check_module.cmd_drift_check(args)


def test_drift_check_invalid_commit(repo_with_unchanged_claim, capsys, monkeypatch):
    """Test drift-check with invalid from_commit (gracefully returns needs-revalidation)."""
    repo, _, _ = repo_with_unchanged_claim
    monkeypatch.chdir(repo)

    args = argparse.Namespace(
        from_commit="0000000000000000000000000000000000000000",
        to_commit="HEAD",
        json=False,
    )

    # Should handle gracefully and report needs-revalidation
    rc = _drift_check_module.cmd_drift_check(args)
    # Non-zero because the claim status is needs-revalidation (not unchanged)
    assert rc != 0

    out = capsys.readouterr().out
    assert "needs-revalidation" in out


# --- Text output format test -------------------------------------------------------


def test_drift_check_text_format(repo_with_unchanged_claim, capsys, monkeypatch):
    """Test that text output is human-readable and includes all key info."""
    repo, commit_a, commit_b = repo_with_unchanged_claim
    monkeypatch.chdir(repo)

    args = argparse.Namespace(
        from_commit=commit_a,
        to_commit=commit_b,
        json=False,
    )

    rc = _drift_check_module.cmd_drift_check(args)
    assert rc == 0

    out = capsys.readouterr().out
    lines = out.strip().split("\n")

    # Should have at least one line with the result
    assert lines
    # Each line should be a space-separated result with status, path, lines
    for line in lines:
        if line:  # Skip empty lines
            # Format: status source_path lines commit_a commit_b [detail]
            parts = line.split()
            assert len(parts) >= 2  # At least status and source_path
            assert parts[0] in [
                "unchanged",
                "moved",
                "changed",
                "deleted",
                "needs-revalidation",
            ]


# --- Register function test -------------------------------------------------------


def test_drift_check_register():
    """Test that drift-check command registers correctly with argparse."""
    parser = argparse.ArgumentParser(prog="dominion-breaker")
    sub = parser.add_subparsers(dest="command")

    # Register the drift-check command
    _drift_check_module.register(sub)

    # Parse arguments
    args = parser.parse_args(["drift-check", "--from", "abc123", "--to", "def456"])

    assert args.command == "drift-check"
    assert args.from_commit == "abc123"
    assert args.to_commit == "def456"
    assert args.json is False
    assert hasattr(args, "func")
    assert args.func == _drift_check_module.cmd_drift_check


def test_drift_check_register_json_flag():
    """Test that --json flag is properly registered."""
    parser = argparse.ArgumentParser(prog="dominion-breaker")
    sub = parser.add_subparsers(dest="command")

    _drift_check_module.register(sub)

    args = parser.parse_args(["drift-check", "--to", "def456", "--json"])
    assert args.json is True
