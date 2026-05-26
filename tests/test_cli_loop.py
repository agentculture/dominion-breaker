"""t14 — agent-drivable end-to-end smoke test (covers c2, h7).

Drives the full decomposition loop — ``scan -> claim -> fact -> flow ->
reconcile -> report`` — through the *real* top-level CLI entry point
(:func:`dominion_breaker.cli.main`), using ONLY documented verbs and no LLM.
This is the proof of claim c2/h7: an agent (or subagent) can drive the whole
loop from the CLI surface alone, and the human-readable artifacts come out the
other side.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from dominion_breaker.cli import main


def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture()
def monolith_repo(tmp_path: Path) -> Iterator[Path]:
    """A throwaway git repo with one source file, cwd-ed into for the test."""
    _git(["init"], tmp_path)
    _git(["config", "user.email", "t@example.com"], tmp_path)
    _git(["config", "user.name", "Test"], tmp_path)
    (tmp_path / "payment.py").write_text(
        "class PaymentService:\n" "    def execute(self):\n" "        return 1\n"
    )
    _git(["add", "-A"], tmp_path)
    _git(["commit", "-m", "init"], tmp_path)

    prev = Path.cwd()
    os.chdir(tmp_path)
    try:
        yield tmp_path
    finally:
        os.chdir(prev)


def test_agent_can_drive_full_loop_via_cli(
    monolith_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 1. scan: capture the snapshot + discover candidates.
    assert main(["scan", "."]) == 0
    assert (monolith_repo / ".dominion" / "snapshot.json").is_file()

    # 2. claim an entity (acquire its lease + create its file).
    assert main(["claim", "Payment", "--agent", "a1"]) == 0
    entity_file = monolith_repo / ".dominion" / "entities" / "Payment.json"
    assert entity_file.is_file()

    # 3. fact: write a cited boundary claim. Commit + date come from snapshot.
    assert (
        main(
            [
                "fact",
                "Payment",
                "--claim",
                "owns execution lifecycle",
                "--source",
                "payment.py",
                "--lines",
                "1-3",
                "--confidence",
                "high",
                "--reason",
                "state transition lives here",
                "--agent",
                "a1",
            ]
        )
        == 0
    )
    entity = json.loads(entity_file.read_text())
    assert entity["claims"], "the cited claim must be persisted"

    # 4. flow: assert a cross-entity dependency.
    assert (
        main(
            [
                "flow",
                "Payment",
                "--to",
                "Invoice",
                "--type",
                "dependency",
                "--agent",
                "a1",
            ]
        )
        == 0
    )

    # 5. reconcile: the uncorroborated flow surfaces, naming BOTH endpoints.
    capsys.readouterr()  # drain prior output
    assert main(["reconcile"]) == 0
    reconcile_out = capsys.readouterr().out
    assert "Payment" in reconcile_out and "Invoice" in reconcile_out

    # 6. report: a human-readable artifact carrying the cited claim.
    assert main(["report", "Payment"]) == 0
    report_out = capsys.readouterr().out
    assert "owns execution lifecycle" in report_out
    assert "payment.py@" in report_out  # the citation anchor


def test_loop_uses_no_llm_or_network() -> None:
    """h11/c6 sanity at the CLI layer: the entry module imports no LLM/net client."""
    import dominion_breaker.cli as cli_pkg

    src = Path(cli_pkg.__file__).read_text()
    for forbidden in ("import openai", "import anthropic", "import requests", "import socket"):
        assert forbidden not in src
