"""t16 — end-to-end fleet integration test (covers c1, h5, c7, h12).

The acceptance test for the whole loop. Two agents each claim a DISTINCT entity
and write cited claims + flows; ``reconcile`` surfaces a deliberately-induced
cross-entity conflict naming BOTH entities; and after a synthetic commit
``drift-check`` flips at least one claim's status. Every assertion is made
against the real CLI entry point's output — no LLM anywhere in the loop.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from dominion_breaker.cli import main


def _git(args: list[str], cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture()
def monolith(tmp_path: Path) -> Iterator[Path]:
    """A two-file monolith in a git repo, cwd-ed into for the test."""
    _git(["init"], tmp_path)
    _git(["config", "user.email", "t@example.com"], tmp_path)
    _git(["config", "user.name", "Test"], tmp_path)
    (tmp_path / "payment.py").write_text(
        "class PaymentService:\n    def execute(self):\n        return 1\n"
    )
    (tmp_path / "invoice.py").write_text("class Invoice:\n    status = None\n")
    _git(["add", "-A"], tmp_path)
    _git(["commit", "-m", "init"], tmp_path)

    prev = Path.cwd()
    os.chdir(tmp_path)
    try:
        yield tmp_path
    finally:
        os.chdir(prev)


def test_two_agent_fleet_conflict_and_drift(
    monolith: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = monolith

    assert main(["scan", "."]) == 0

    # --- Agent a1 owns Payment: cited claim + asserts a dependency on Invoice.
    assert main(["claim", "Payment", "--agent", "a1"]) == 0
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
    assert (
        main(["flow", "Payment", "--to", "Invoice", "--type", "dependency", "--agent", "a1"]) == 0
    )

    # --- Agent a2 owns Invoice: cited claim + DENIES the Payment->Invoice flow.
    assert main(["claim", "Invoice", "--agent", "a2"]) == 0
    assert (
        main(
            [
                "fact",
                "Invoice",
                "--claim",
                "owns invoice records",
                "--source",
                "invoice.py",
                "--lines",
                "1-2",
                "--confidence",
                "high",
                "--reason",
                "invoice state lives here",
                "--agent",
                "a2",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "flow",
                "Payment",
                "--to",
                "Invoice",
                "--type",
                "dependency",
                "--stance",
                "deny",
                "--agent",
                "a2",
            ]
        )
        == 0
    )

    # Both entities are owned and carry a cited claim.
    entities_dir = repo / ".dominion" / "entities"
    assert (entities_dir / "Payment.json").is_file()
    assert (entities_dir / "Invoice.json").is_file()

    # --- reconcile surfaces the conflict, naming BOTH endpoints.
    capsys.readouterr()
    assert main(["reconcile"]) == 0
    reconcile_out = capsys.readouterr().out
    assert "CONTESTED" in reconcile_out.upper()
    assert "Payment" in reconcile_out and "Invoice" in reconcile_out

    # --- Synthetic commit B rewrites payment.py's cited lines.
    (repo / "payment.py").write_text(
        "class PaymentGateway:\n    def run(self, amount):\n        return amount * 2\n"
    )
    _git(["add", "-A"], repo)
    _git(["commit", "-m", "refactor payment"], repo)
    commit_b = _git(["rev-parse", "HEAD"], repo)

    # --- drift-check flips at least one claim, and signals staleness via exit code.
    capsys.readouterr()
    rc = main(["drift-check", "--to", commit_b])
    drift_out = capsys.readouterr().out
    assert rc != 0, "a stale claim must make drift-check exit non-zero"
    assert "payment.py" in drift_out and "changed" in drift_out
    # The untouched claim stays unchanged — drift is precise, not blanket.
    assert "invoice.py" in drift_out and "unchanged" in drift_out
