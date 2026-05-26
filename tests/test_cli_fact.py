"""Tests for ``dominion-breaker fact`` — the cited boundary-claim verb.

TDD: these tests are written first, before the implementation.

Testing strategy (module not yet wired into global CLI):
  - Build a throwaway argparse parser.
  - Call ``register(sub)`` to add the ``fact`` sub-command.
  - Parse argv and call ``args.func(args)``.
  - Use a real temp git repo (``git init`` + commit) as cwd via
    ``monkeypatch.chdir`` so ``snapshot()`` works.
  - Use ``capsys`` to capture stdout / stderr.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import pytest

from dominion_breaker.cli._commands.fact import register
from dominion_breaker.cli._errors import EXIT_USER_ERROR, CliError

# ---------------------------------------------------------------------------
# Fixture: a real temp git repo with one commit
# ---------------------------------------------------------------------------


@pytest.fixture()
def git_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a minimal git repo in *tmp_path* and cd into it.

    Returns the path so tests can inspect ``.dominion/entities/``.
    """
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=str(tmp_path),
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=str(tmp_path),
        check=True,
        capture_output=True,
    )
    # Create a source file and commit it
    src = tmp_path / "module.py"
    src.write_text("# placeholder\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=str(tmp_path),
        check=True,
        capture_output=True,
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


# ---------------------------------------------------------------------------
# Helper: build a throwaway parser with ``fact`` registered
# ---------------------------------------------------------------------------


def _make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dominion-breaker")
    sub = parser.add_subparsers(dest="command")
    register(sub)
    return parser


def _run(argv: list[str]) -> argparse.Namespace:
    """Parse *argv* and call the handler; return the namespace."""
    parser = _make_parser()
    args = parser.parse_args(argv)
    args.func(args)
    return args


# ---------------------------------------------------------------------------
# Happy-path: a valid fact persists with commit+date from HEAD
# ---------------------------------------------------------------------------


def test_fact_persists_entity_file(git_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Running ``fact`` stores a claim in .dominion/entities/<Entity>.json."""
    _run(
        [
            "fact",
            "Billing",
            "--claim",
            "Billing module owns payment processing",
            "--source",
            "module.py",
            "--lines",
            "1-10",
            "--confidence",
            "high",
            "--reason",
            "clearly delineated in module header",
        ]
    )

    entity_file = git_repo / ".dominion" / "entities" / "Billing.json"
    assert entity_file.exists(), "entity file must be created"

    data = json.loads(entity_file.read_text(encoding="utf-8"))
    assert data["entity"] == "Billing"
    claims = data["claims"]
    assert len(claims) == 1

    claim = claims[0]
    assert claim["text"] == "Billing module owns payment processing"
    # Evidence fields present
    ev = claim["evidence"]
    assert ev["source_path"] == "module.py"
    assert ev["lines"] == "1-10"
    assert ev["confidence"] == "high"
    assert ev["reason"] == "clearly delineated in module header"
    # commit and commit_date come from snapshot(), NOT from user-supplied flags
    assert ev["commit"], "commit must be non-empty"
    assert ev["commit_date"], "commit_date must be non-empty"


def test_fact_commit_matches_head(git_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The evidence commit hash must match the repo HEAD sha."""
    import subprocess as _sp

    head = _sp.run(
        ["git", "rev-parse", "HEAD"],
        cwd=str(git_repo),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    _run(
        [
            "fact",
            "Auth",
            "--claim",
            "Auth handles token refresh",
            "--source",
            "module.py",
            "--lines",
            "5-15",
            "--confidence",
            "medium",
            "--reason",
            "seen in code",
        ]
    )

    entity_file = git_repo / ".dominion" / "entities" / "Auth.json"
    data = json.loads(entity_file.read_text(encoding="utf-8"))
    ev = data["claims"][0]["evidence"]
    assert ev["commit"] == head


def test_fact_json_mode_emits_structured_output(
    git_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """--json flag causes structured JSON output on stdout."""
    _run(
        [
            "fact",
            "Billing",
            "--claim",
            "Billing owns invoicing",
            "--source",
            "module.py",
            "--confidence",
            "low",
            "--reason",
            "guessed",
            "--json",
        ]
    )
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["entity"] == "Billing"
    assert "claim" in payload
    ev = payload["claim"]["evidence"]
    assert ev["confidence"] == "low"


def test_fact_appends_multiple_claims(git_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Running fact twice on the same entity accumulates both claims."""
    for claim_text in ["Claim one", "Claim two"]:
        _run(
            [
                "fact",
                "Payments",
                "--claim",
                claim_text,
                "--source",
                "module.py",
                "--confidence",
                "high",
                "--reason",
                "test",
            ]
        )

    entity_file = git_repo / ".dominion" / "entities" / "Payments.json"
    data = json.loads(entity_file.read_text(encoding="utf-8"))
    assert len(data["claims"]) == 2
    texts = [c["text"] for c in data["claims"]]
    assert "Claim one" in texts
    assert "Claim two" in texts


def test_fact_custom_agent_owner(git_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--agent flag sets the entity owner."""
    _run(
        [
            "fact",
            "Inventory",
            "--claim",
            "Inventory tracks stock",
            "--source",
            "module.py",
            "--confidence",
            "medium",
            "--reason",
            "stated in docstring",
            "--agent",
            "inventory-agent",
        ]
    )

    entity_file = git_repo / ".dominion" / "entities" / "Inventory.json"
    data = json.loads(entity_file.read_text(encoding="utf-8"))
    assert data["owner"] == "inventory-agent"


# ---------------------------------------------------------------------------
# Error path: missing or invalid provenance fields → CliError, NOT traceback
# ---------------------------------------------------------------------------


def test_fact_missing_source_raises_cli_error(git_repo: Path) -> None:
    """Omitting --source raises CliError(EXIT_USER_ERROR)."""
    with pytest.raises(CliError) as exc_info:
        _run(
            [
                "fact",
                "Orders",
                "--claim",
                "Orders are managed here",
                "--confidence",
                "high",
                "--reason",
                "obvious",
            ]
        )
    assert exc_info.value.code == EXIT_USER_ERROR


def test_fact_missing_confidence_raises_cli_error(git_repo: Path) -> None:
    """Omitting --confidence raises CliError(EXIT_USER_ERROR)."""
    with pytest.raises(CliError) as exc_info:
        _run(
            [
                "fact",
                "Orders",
                "--claim",
                "Orders are managed here",
                "--source",
                "module.py",
                "--reason",
                "obvious",
            ]
        )
    assert exc_info.value.code == EXIT_USER_ERROR


def test_fact_invalid_confidence_raises_cli_error(git_repo: Path) -> None:
    """An invalid --confidence value (not high/medium/low) raises CliError(EXIT_USER_ERROR)."""
    with pytest.raises(CliError) as exc_info:
        _run(
            [
                "fact",
                "Orders",
                "--claim",
                "Orders are managed here",
                "--source",
                "module.py",
                "--confidence",
                "certain",  # invalid
                "--reason",
                "obvious",
            ]
        )
    assert exc_info.value.code == EXIT_USER_ERROR


def test_fact_missing_claim_text_raises_cli_error(git_repo: Path) -> None:
    """Omitting --claim raises CliError(EXIT_USER_ERROR)."""
    with pytest.raises(CliError) as exc_info:
        _run(
            [
                "fact",
                "Orders",
                "--source",
                "module.py",
                "--confidence",
                "high",
                "--reason",
                "obvious",
            ]
        )
    assert exc_info.value.code == EXIT_USER_ERROR


def test_fact_evidence_error_not_propagated_raw(git_repo: Path) -> None:
    """EvidenceError is caught and converted to CliError — no raw traceback."""
    # An empty source path after strip would fail EvidenceError; verify it wraps
    try:
        _run(
            [
                "fact",
                "Orders",
                "--claim",
                "Some claim",
                "--source",
                "   ",  # blank after strip
                "--confidence",
                "high",
                "--reason",
                "test",
            ]
        )
        pytest.fail("Expected CliError to be raised")
    except CliError as e:
        assert e.code == EXIT_USER_ERROR
    except Exception as e:
        pytest.fail(f"Expected CliError, got {type(e).__name__}: {e}")
