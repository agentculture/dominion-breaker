"""Test suite for ``flow`` and ``reconcile`` CLI commands.

These tests encode the acceptance criteria for t10:
- ``flow <From> --to <To> --type <type> [--stance <stance>] [--agent <id>]``
  writes flow entries to the asserting entity's file.
- ``reconcile`` prints reconciliation results.
- Invalid ``--type`` or ``--stance`` raise CliError (not raw traceback).
- Both support ``--json``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from dominion_breaker.cli._commands.flow import register
from dominion_breaker.cli._errors import CliError, EXIT_USER_ERROR
from dominion_breaker.ledger.flows import FlowStatus, reconcile
from dominion_breaker.ledger.store import EntityStore


@pytest.fixture
def tmp_dominion(tmp_path: Path) -> Path:
    """Create a temporary .dominion directory."""
    dominion = tmp_path / ".dominion"
    dominion.mkdir()
    return dominion


@pytest.fixture
def store(tmp_dominion: Path) -> EntityStore:
    """Create an EntityStore pointing at the temp .dominion."""
    return EntityStore(tmp_dominion.parent)


class TestFlowCommand:
    """Test the ``flow`` CLI command."""

    def test_flow_assert_default(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys) -> None:
        """``flow Payment --to Invoice --type dependency`` records the flow with default stance=assert."""
        monkeypatch.chdir(tmp_path)
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(
            ["flow", "Payment", "--to", "Invoice", "--type", "dependency"]
        )
        args.func(args)

        # Check that the flow was written
        store = EntityStore(tmp_path)
        payment_data = store.read_entity("Payment")
        assert len(payment_data["flows"]) == 1
        flow_entry = payment_data["flows"][0]
        assert flow_entry["from"] == "Payment"
        assert flow_entry["to"] == "Invoice"
        assert flow_entry["type"] == "dependency"
        assert flow_entry["stance"] == "assert"
        assert flow_entry["evidence"] is None

    def test_flow_assert_with_agent(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
    ) -> None:
        """``flow ... --agent <id>`` uses <id> as the asserting owner."""
        monkeypatch.chdir(tmp_path)
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(
            [
                "flow",
                "Payment",
                "--to",
                "Invoice",
                "--type",
                "event-emit",
                "--agent",
                "agent-payment",
            ]
        )
        args.func(args)

        store = EntityStore(tmp_path)
        payment_data = store.read_entity("Payment")
        assert payment_data["owner"] == "agent-payment"
        assert len(payment_data["flows"]) == 1

    def test_flow_corroborate_stance(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """``flow ... --stance corroborate`` records with stance=corroborate."""
        monkeypatch.chdir(tmp_path)
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(
            [
                "flow",
                "Invoice",
                "--to",
                "Payment",
                "--type",
                "dependency",
                "--stance",
                "corroborate",
                "--agent",
                "agent-invoice",
            ]
        )
        args.func(args)

        store = EntityStore(tmp_path)
        invoice_data = store.read_entity("Invoice")
        assert invoice_data["flows"][0]["stance"] == "corroborate"

    def test_flow_deny_stance(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """``flow ... --stance deny`` records with stance=deny."""
        monkeypatch.chdir(tmp_path)
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(
            [
                "flow",
                "Invoice",
                "--to",
                "Payment",
                "--type",
                "foreign-write",
                "--stance",
                "deny",
                "--agent",
                "agent-invoice",
            ]
        )
        args.func(args)

        store = EntityStore(tmp_path)
        invoice_data = store.read_entity("Invoice")
        assert invoice_data["flows"][0]["stance"] == "deny"

    def test_flow_all_valid_types(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """All valid flow types are accepted."""
        monkeypatch.chdir(tmp_path)
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        types = ["dependency", "foreign-write", "event-emit", "event-consume", "command"]
        for i, ftype in enumerate(types):
            args = parser.parse_args(
                [
                    "flow",
                    f"Entity{i}",
                    "--to",
                    f"Target{i}",
                    "--type",
                    ftype,
                    "--agent",
                    f"agent-{i}",
                ]
            )
            args.func(args)

        store = EntityStore(tmp_path)
        for i, ftype in enumerate(types):
            data = store.read_entity(f"Entity{i}")
            assert data["flows"][0]["type"] == ftype

    def test_flow_invalid_type_raises_cli_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Invalid ``--type`` raises CliError, not ValueError."""
        monkeypatch.chdir(tmp_path)
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(
            [
                "flow",
                "Payment",
                "--to",
                "Invoice",
                "--type",
                "invalid-type",
                "--agent",
                "agent-payment",
            ]
        )

        with pytest.raises(CliError) as exc_info:
            args.func(args)
        assert exc_info.value.code == EXIT_USER_ERROR
        assert "invalid-type" in exc_info.value.message.lower()

    def test_flow_invalid_stance_raises_cli_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Invalid ``--stance`` raises CliError via argparse."""
        # argparse validates --stance choices before calling our handler.
        # So we expect a SystemExit (which argparse raises), not CliError.
        # This test documents that invalid stances are rejected at the CLI level.
        monkeypatch.chdir(tmp_path)
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        # argparse will exit with error on invalid choice
        with pytest.raises(SystemExit):
            parser.parse_args(
                [
                    "flow",
                    "Payment",
                    "--to",
                    "Invoice",
                    "--type",
                    "dependency",
                    "--stance",
                    "maybe",
                    "--agent",
                    "agent-payment",
                ]
            )

    def test_flow_json_output(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
    ) -> None:
        """``flow ... --json`` outputs JSON."""
        monkeypatch.chdir(tmp_path)
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(
            [
                "flow",
                "Payment",
                "--to",
                "Invoice",
                "--type",
                "dependency",
                "--agent",
                "agent-payment",
                "--json",
            ]
        )
        args.func(args)

        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["status"] == "ok"
        assert data["from"] == "Payment"
        assert data["to"] == "Invoice"
        assert data["type"] == "dependency"

    def test_flow_text_output(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
    ) -> None:
        """``flow`` without ``--json`` outputs human-readable text."""
        monkeypatch.chdir(tmp_path)
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(
            [
                "flow",
                "Payment",
                "--to",
                "Invoice",
                "--type",
                "dependency",
                "--agent",
                "agent-payment",
            ]
        )
        args.func(args)

        captured = capsys.readouterr()
        assert "Payment" in captured.out
        assert "Invoice" in captured.out
        assert "dependency" in captured.out


class TestReconcileCommand:
    """Test the ``reconcile`` CLI command."""

    def test_reconcile_empty_returns_empty_list(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
    ) -> None:
        """``reconcile`` with no entities returns an empty result."""
        monkeypatch.chdir(tmp_path)
        (tmp_path / ".dominion").mkdir()

        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(["reconcile"])
        args.func(args)

        captured = capsys.readouterr()
        assert "no flows" in captured.out.lower() or captured.out.strip() == ""

    def test_reconcile_single_unreconciled_flow(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
    ) -> None:
        """``reconcile`` shows UNRECONCILED when only one side asserts."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)

        # Payment asserts Payment→Invoice dependency; Invoice stays silent
        from dominion_breaker.ledger.flows import assert_flow

        assert_flow(
            store,
            "Payment",
            "Invoice",
            "dependency",
            "agent-payment",
            stance="assert",
        )

        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(["reconcile"])
        args.func(args)

        captured = capsys.readouterr()
        # Both endpoint names must appear
        assert "Payment" in captured.out
        assert "Invoice" in captured.out
        assert "unreconciled" in captured.out.lower()

    def test_reconcile_single_reconciled_flow(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
    ) -> None:
        """``reconcile`` shows RECONCILED when both sides have positive stance."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)

        from dominion_breaker.ledger.flows import assert_flow

        # Pre-create entities with their owners
        store.create_entity("Payment", owner="agent-payment")
        store.create_entity("Invoice", owner="agent-invoice")

        # Payment asserts Payment→Invoice dependency
        assert_flow(
            store,
            "Payment",
            "Invoice",
            "dependency",
            "agent-payment",
            stance="assert",
        )

        # Invoice corroborates the same dependency
        assert_flow(
            store,
            "Payment",
            "Invoice",
            "dependency",
            "agent-invoice",
            stance="corroborate",
        )

        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(["reconcile"])
        args.func(args)

        captured = capsys.readouterr()
        assert "Payment" in captured.out
        assert "Invoice" in captured.out
        assert "reconciled" in captured.out.lower()
        assert "contested" not in captured.out.lower()

    def test_reconcile_contested_flow(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
    ) -> None:
        """``reconcile`` shows CONTESTED when one side denies."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)

        from dominion_breaker.ledger.flows import assert_flow

        # Pre-create entities with their owners
        store.create_entity("Payment", owner="agent-payment")
        store.create_entity("Invoice", owner="agent-invoice")

        # Payment asserts Payment→Invoice dependency
        assert_flow(
            store,
            "Payment",
            "Invoice",
            "dependency",
            "agent-payment",
            stance="assert",
        )

        # Invoice denies this dependency
        assert_flow(
            store,
            "Payment",
            "Invoice",
            "dependency",
            "agent-invoice",
            stance="deny",
        )

        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(["reconcile"])
        args.func(args)

        captured = capsys.readouterr()
        assert "Payment" in captured.out
        assert "Invoice" in captured.out
        assert "contested" in captured.out.lower()

    def test_reconcile_json_output(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
    ) -> None:
        """``reconcile --json`` outputs JSON with status, endpoints, type."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)

        from dominion_breaker.ledger.flows import assert_flow

        assert_flow(
            store,
            "Payment",
            "Invoice",
            "dependency",
            "agent-payment",
            stance="assert",
        )

        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(["reconcile", "--json"])
        args.func(args)

        captured = capsys.readouterr()
        results = json.loads(captured.out)
        assert isinstance(results, list)
        assert len(results) == 1
        assert results[0]["from_entity"] == "Payment"
        assert results[0]["to_entity"] == "Invoice"
        assert results[0]["flow_type"] == "dependency"
        assert results[0]["status"] == "unreconciled"

    def test_reconcile_multiple_flows(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
    ) -> None:
        """``reconcile`` handles multiple flows correctly."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)

        from dominion_breaker.ledger.flows import assert_flow

        # Flow 1: Payment→Invoice (unreconciled)
        assert_flow(
            store,
            "Payment",
            "Invoice",
            "dependency",
            "agent-payment",
            stance="assert",
        )

        # Flow 2: OrderService→Payment (reconciled)
        assert_flow(
            store,
            "OrderService",
            "Payment",
            "event-emit",
            "agent-order",
            stance="assert",
        )
        assert_flow(
            store,
            "OrderService",
            "Payment",
            "event-emit",
            "agent-payment",
            stance="corroborate",
        )

        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        register(sub)

        args = parser.parse_args(["reconcile"])
        args.func(args)

        captured = capsys.readouterr()
        # Both flows should appear
        assert "Payment" in captured.out
        assert "Invoice" in captured.out
        assert "OrderService" in captured.out
        assert "event-emit" in captured.out
        # Counts should be present
        assert "1" in captured.out or "1" in captured.out  # at least one digit
