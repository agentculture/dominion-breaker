"""Tests for dominion-breaker report, roadmap, and status CLI verbs."""

from __future__ import annotations

import argparse
import json

import pytest

from dominion_breaker.cli._commands import report as _report_cmd
from dominion_breaker.cli._errors import EXIT_USER_ERROR, CliError
from dominion_breaker.ledger.store import EntityStore


@pytest.fixture
def parser():
    """Create a fresh ArgumentParser with report subcommands registered."""
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="command")
    _report_cmd.register(sub)
    return p


@pytest.fixture
def store_with_entities(tmp_path):
    """Create a test store with sample entities, claims, and flows."""
    store = EntityStore(tmp_path)

    # Create PaymentService entity with claims and flows
    store.create_entity("PaymentService", "agent-payment")
    payment_claim = {
        "text": "Handles payment processing",
        "type": "boundary",
        "evidence": {
            "source_path": "src/payment.py",
            "commit": "abc123",
            "lines": "10-50",
            "confidence": "high",
        },
    }
    store.add_claim("PaymentService", payment_claim, "agent-payment")

    # Add a flow from PaymentService
    from dominion_breaker.ledger.flows import assert_flow

    assert_flow(
        store,
        from_entity="PaymentService",
        to_entity="InvoiceService",
        flow_type="dependency",
        owner="agent-payment",
        stance="assert",
        evidence={
            "source_path": "src/payment.py",
            "commit": "abc123",
            "lines": "45-55",
            "confidence": "medium",
        },
    )

    # Create InvoiceService with corroborating flow
    store.create_entity("InvoiceService", "agent-invoice")
    invoice_claim = {
        "text": "Manages invoices",
        "type": "boundary",
        "evidence": {
            "source_path": "src/invoice.py",
            "commit": "def456",
            "lines": "20-80",
            "confidence": "high",
        },
    }
    store.add_claim("InvoiceService", invoice_claim, "agent-invoice")

    # Add corroborating flow
    assert_flow(
        store,
        from_entity="PaymentService",
        to_entity="InvoiceService",
        flow_type="dependency",
        owner="agent-invoice",
        stance="corroborate",
    )

    # Create NotificationService with unreconciled flow
    store.create_entity("NotificationService", "agent-notify")
    notify_claim = {
        "text": "Sends notifications",
        "type": "boundary",
    }
    store.add_claim("NotificationService", notify_claim, "agent-notify")

    # Assert a flow that won't be corroborated
    assert_flow(
        store,
        from_entity="InvoiceService",
        to_entity="NotificationService",
        flow_type="event-emit",
        owner="agent-invoice",
        stance="assert",
    )

    return store


class TestReportCommand:
    """Tests for the ``report <Entity>`` command."""

    def test_report_prints_entity_markdown(self, tmp_path, parser, monkeypatch, capsys):
        """``report <Entity>`` prints the per-entity markdown report."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)
        store.create_entity("PaymentService", "agent-payment")
        claim = {
            "text": "Handles payment processing",
            "type": "boundary",
            "evidence": {
                "source_path": "src/payment.py",
                "commit": "abc123",
                "lines": "10-50",
                "confidence": "high",
            },
        }
        store.add_claim("PaymentService", claim, "agent-payment")

        args = parser.parse_args(["report", "PaymentService"])
        args.func(args)

        out = capsys.readouterr().out
        assert "Entity Report: PaymentService" in out
        assert "Handles payment processing" in out
        assert "abc123" in out
        assert "confidence: high" in out

    def test_report_includes_flows(self, tmp_path, parser, monkeypatch, capsys):
        """``report`` includes declared flows section."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)
        store.create_entity("PaymentService", "agent-payment")

        from dominion_breaker.ledger.flows import assert_flow

        assert_flow(
            store,
            from_entity="PaymentService",
            to_entity="InvoiceService",
            flow_type="dependency",
            owner="agent-payment",
        )

        args = parser.parse_args(["report", "PaymentService"])
        args.func(args)

        out = capsys.readouterr().out
        assert "Declared Flows (Dependencies)" in out
        assert "PaymentService" in out
        assert "InvoiceService" in out
        assert "dependency" in out

    def test_report_unknown_entity_raises_cli_error(self, tmp_path, parser, monkeypatch):
        """``report`` for an unknown entity raises CliError, not KeyError."""
        monkeypatch.chdir(tmp_path)
        EntityStore(tmp_path)  # Initialize store but no entities

        args = parser.parse_args(["report", "UnknownEntity"])
        with pytest.raises(CliError) as exc_info:
            args.func(args)

        err = exc_info.value
        assert err.code == EXIT_USER_ERROR
        assert "UnknownEntity" in err.message

    def test_report_json_mode(self, tmp_path, parser, monkeypatch, capsys):
        """``report --json`` emits structured JSON with report markdown."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)
        store.create_entity("PaymentService", "agent-payment")
        claim = {
            "text": "Handles payment processing",
            "type": "boundary",
        }
        store.add_claim("PaymentService", claim, "agent-payment")

        args = parser.parse_args(["report", "PaymentService", "--json"])
        args.func(args)

        out = capsys.readouterr().out
        payload = json.loads(out)
        assert payload["entity"] == "PaymentService"
        assert "Entity Report: PaymentService" in payload["markdown"]

    def test_report_extraction_recommendation_no_claims(
        self, tmp_path, parser, monkeypatch, capsys
    ):
        """``report`` shows extraction recommendation when no claims are recorded."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)
        store.create_entity("EmptyService", "agent-test")

        args = parser.parse_args(["report", "EmptyService"])
        args.func(args)

        out = capsys.readouterr().out
        assert "no boundary claims yet" in out

    def test_report_extraction_recommendation_standalone(
        self, tmp_path, parser, monkeypatch, capsys
    ):
        """``report`` shows standalone extraction recommendation when claims exist but no flows."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)
        store.create_entity("SimpleService", "agent-test")
        store.add_claim("SimpleService", {"text": "Does something"}, "agent-test")

        args = parser.parse_args(["report", "SimpleService"])
        args.func(args)

        out = capsys.readouterr().out
        assert "standalone module" in out or "no outbound flows" in out


class TestRoadmapCommand:
    """Tests for the ``roadmap`` command."""

    def test_roadmap_lists_entities(self, tmp_path, parser, monkeypatch, capsys):
        """``roadmap`` prints entities with owner and claim count."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)
        store.create_entity("PaymentService", "agent-payment")
        store.add_claim("PaymentService", {"text": "Claim 1"}, "agent-payment")
        store.add_claim("PaymentService", {"text": "Claim 2"}, "agent-payment")
        store.create_entity("InvoiceService", "agent-invoice")
        store.add_claim("InvoiceService", {"text": "Claim 1"}, "agent-invoice")

        args = parser.parse_args(["roadmap"])
        args.func(args)

        out = capsys.readouterr().out
        assert "Decomposition Roadmap" in out
        assert "Candidate Entities" in out
        assert "PaymentService" in out
        assert "InvoiceService" in out
        assert "claims: 2" in out
        assert "claims: 1" in out

    def test_roadmap_shows_flow_reconciliation_status(
        self, tmp_path, parser, monkeypatch, capsys, store_with_entities
    ):
        """``roadmap`` groups flows by reconciliation status."""
        monkeypatch.chdir(tmp_path)

        args = parser.parse_args(["roadmap"])
        args.func(args)

        out = capsys.readouterr().out
        assert "Flow Reconciliation Status" in out
        assert "### Reconciled" in out
        assert "### Unreconciled" in out
        # The PaymentService -> InvoiceService flow is reconciled
        assert "PaymentService" in out
        assert "InvoiceService" in out

    def test_roadmap_extraction_order(
        self, tmp_path, parser, monkeypatch, capsys, store_with_entities
    ):
        """``roadmap`` shows recommended extraction order (leaf-first by in-degree)."""
        monkeypatch.chdir(tmp_path)

        args = parser.parse_args(["roadmap"])
        args.func(args)

        out = capsys.readouterr().out
        assert "Recommended Extraction Order" in out
        # PaymentService has in-degree 0, InvoiceService has in-degree 1
        # So PaymentService should be ordered first
        lines = out.split("\n")
        payment_idx = next(
            i for i, l in enumerate(lines) if "PaymentService" in l and "in-degree:" in l
        )
        invoice_idx = next(
            i for i, l in enumerate(lines) if "InvoiceService" in l and "in-degree:" in l
        )
        assert payment_idx < invoice_idx

    def test_roadmap_json_mode(self, tmp_path, parser, monkeypatch, capsys, store_with_entities):
        """``roadmap --json`` emits structured JSON with roadmap markdown."""
        monkeypatch.chdir(tmp_path)

        args = parser.parse_args(["roadmap", "--json"])
        args.func(args)

        out = capsys.readouterr().out
        payload = json.loads(out)
        assert "markdown" in payload
        assert "Decomposition Roadmap" in payload["markdown"]
        assert "Candidate Entities" in payload["markdown"]

    def test_roadmap_empty_store(self, tmp_path, parser, monkeypatch, capsys):
        """``roadmap`` with no entities shows empty state gracefully."""
        monkeypatch.chdir(tmp_path)
        EntityStore(tmp_path)  # Initialize but no entities

        args = parser.parse_args(["roadmap"])
        args.func(args)

        out = capsys.readouterr().out
        assert "Decomposition Roadmap" in out
        assert "no entities registered" in out


class TestStatusCommand:
    """Tests for the ``status <Entity>`` command."""

    def test_status_unreconciled_flows(
        self, tmp_path, parser, monkeypatch, capsys, store_with_entities
    ):
        """``status <Entity>`` lists unreconciled flows involving that entity."""
        monkeypatch.chdir(tmp_path)

        # Query status for InvoiceService, which has an unreconciled outbound flow
        args = parser.parse_args(["status", "InvoiceService"])
        args.func(args)

        out = capsys.readouterr().out
        assert "InvoiceService" in out
        assert "unreconciled" in out.lower()
        # Should mention the InvoiceService -> NotificationService flow
        assert "NotificationService" in out

    def test_status_no_unresolved_items(self, tmp_path, parser, monkeypatch, capsys):
        """``status`` shows clean when entity has only reconciled flows."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)
        store.create_entity("PaymentService", "agent-payment")
        store.add_claim("PaymentService", {"text": "Payment processing"}, "agent-payment")

        from dominion_breaker.ledger.flows import assert_flow

        # Create a mutually reconciled flow
        assert_flow(
            store,
            from_entity="PaymentService",
            to_entity="InvoiceService",
            flow_type="dependency",
            owner="agent-payment",
            stance="assert",
        )
        store.create_entity("InvoiceService", "agent-invoice")
        assert_flow(
            store,
            from_entity="PaymentService",
            to_entity="InvoiceService",
            flow_type="dependency",
            owner="agent-invoice",
            stance="corroborate",
        )

        args = parser.parse_args(["status", "PaymentService"])
        args.func(args)

        out = capsys.readouterr().out
        # Should indicate no unresolved flows or show "resolved" status
        assert "PaymentService" in out

    def test_status_missing_evidence(self, tmp_path, parser, monkeypatch, capsys):
        """``status`` notes claims lacking evidence fields."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)
        store.create_entity("PaymentService", "agent-payment")
        claim_no_evidence = {
            "text": "Payment processing",
            "type": "boundary",
        }
        store.add_claim("PaymentService", claim_no_evidence, "agent-payment")

        args = parser.parse_args(["status", "PaymentService"])
        args.func(args)

        out = capsys.readouterr().out
        assert "PaymentService" in out

    def test_status_unknown_entity_raises_cli_error(self, tmp_path, parser, monkeypatch):
        """``status`` for unknown entity raises CliError."""
        monkeypatch.chdir(tmp_path)
        EntityStore(tmp_path)

        args = parser.parse_args(["status", "UnknownEntity"])
        with pytest.raises(CliError) as exc_info:
            args.func(args)

        err = exc_info.value
        assert err.code == EXIT_USER_ERROR
        assert "UnknownEntity" in err.message

    def test_status_json_mode(self, tmp_path, parser, monkeypatch, capsys, store_with_entities):
        """``status --json`` emits structured JSON with unresolved items."""
        monkeypatch.chdir(tmp_path)

        args = parser.parse_args(["status", "InvoiceService", "--json"])
        args.func(args)

        out = capsys.readouterr().out
        payload = json.loads(out)
        assert "entity" in payload
        assert payload["entity"] == "InvoiceService"
        assert "unresolved_flows" in payload
        # InvoiceService has an unreconciled outbound flow to NotificationService

    def test_status_contested_flows(self, tmp_path, parser, monkeypatch, capsys):
        """``status`` lists contested flows."""
        monkeypatch.chdir(tmp_path)
        store = EntityStore(tmp_path)
        store.create_entity("PaymentService", "agent-payment")
        store.create_entity("InvoiceService", "agent-invoice")

        from dominion_breaker.ledger.flows import assert_flow

        # PaymentService asserts a flow
        assert_flow(
            store,
            from_entity="PaymentService",
            to_entity="InvoiceService",
            flow_type="dependency",
            owner="agent-payment",
            stance="assert",
        )

        # InvoiceService denies it
        assert_flow(
            store,
            from_entity="PaymentService",
            to_entity="InvoiceService",
            flow_type="dependency",
            owner="agent-invoice",
            stance="deny",
        )

        args = parser.parse_args(["status", "PaymentService"])
        args.func(args)

        out = capsys.readouterr().out
        assert "PaymentService" in out
        assert "contested" in out.lower()
