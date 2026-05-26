"""Tests for the flow model and read-time reconciliation.

A flow entry lives inside the *asserting* entity's JSON file as an element of
its ``"flows"`` list.  ``reconcile(store)`` reads every entity file at
call-time (zero writes), cross-checks each asserted A→B flow against B's
file, and returns a list of ``FlowResult`` objects.

Three statuses:
  RECONCILED   — both endpoints assert or corroborate the same (from, to, type)
  UNRECONCILED — only one endpoint mentions the flow
  CONTESTED    — one endpoint asserts / corroborates and the other denies

All tests use ``tmp_path`` + ``EntityStore``; no shared files are written.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dominion_breaker.ledger.flows import (
    FlowStatus,
    assert_flow,
    reconcile,
)
from dominion_breaker.ledger.store import EntityStore

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_store(tmp_path: Path) -> EntityStore:
    store = EntityStore(tmp_path)
    store.create_entity("Payment", owner="agent-payment")
    store.create_entity("Invoice", owner="agent-invoice")
    return store


# ---------------------------------------------------------------------------
# assert_flow — persistence
# ---------------------------------------------------------------------------


class TestAssertFlow:
    def test_flow_stored_in_asserting_entity_file(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(
            store,
            from_entity="Payment",
            to_entity="Invoice",
            flow_type="dependency",
            owner="agent-payment",
        )
        data = store.read_entity("Payment")
        assert "flows" in data
        assert len(data["flows"]) == 1
        f = data["flows"][0]
        assert f["from"] == "Payment"
        assert f["to"] == "Invoice"
        assert f["type"] == "dependency"
        assert f["stance"] == "assert"

    def test_default_stance_is_assert(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "event-emit", owner="agent-payment")
        flows = store.read_entity("Payment")["flows"]
        assert flows[0]["stance"] == "assert"

    def test_corroborate_stance_stored(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(
            store, "Payment", "Invoice", "dependency", owner="agent-invoice", stance="corroborate"
        )
        flows = store.read_entity("Invoice")["flows"]
        assert flows[0]["stance"] == "corroborate"

    def test_deny_stance_stored(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-invoice", stance="deny")
        flows = store.read_entity("Invoice")["flows"]
        assert flows[0]["stance"] == "deny"

    def test_evidence_stored_when_provided(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        ev = {
            "source_path": "payment/service.py",
            "commit": "abc1234",
            "commit_date": "2026-05-27",
            "confidence": "high",
            "lines": "10-20",
            "reason": "Payment calls Invoice API",
            "claim_id": "",
        }
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-payment", evidence=ev)
        f = store.read_entity("Payment")["flows"][0]
        assert f["evidence"] == ev

    def test_no_evidence_key_absent_when_not_provided(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-payment")
        f = store.read_entity("Payment")["flows"][0]
        # evidence key should be absent (or None) when not provided
        assert f.get("evidence") is None

    def test_flow_does_not_land_in_counterpart_file(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-payment")
        invoice_data = store.read_entity("Invoice")
        # Invoice's file should have no flows entry for this assertion
        assert invoice_data.get("flows", []) == []

    def test_multiple_flows_accumulated(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-payment")
        assert_flow(store, "Payment", "Invoice", "event-emit", owner="agent-payment")
        flows = store.read_entity("Payment")["flows"]
        assert len(flows) == 2
        types = {f["type"] for f in flows}
        assert types == {"dependency", "event-emit"}

    def test_invalid_stance_raises_value_error(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        with pytest.raises(ValueError, match="stance"):
            assert_flow(
                store, "Payment", "Invoice", "dependency", owner="agent-payment", stance="maybe"
            )

    def test_invalid_flow_type_raises_value_error(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        with pytest.raises(ValueError, match="flow_type"):
            assert_flow(store, "Payment", "Invoice", "teleport", owner="agent-payment")


# ---------------------------------------------------------------------------
# reconcile — UNRECONCILED
# ---------------------------------------------------------------------------


class TestReconcileUnreconciled:
    def test_single_sided_assert_is_unreconciled(self, tmp_path: Path) -> None:
        """Payment asserts a dependency on Invoice; Invoice says nothing → UNRECONCILED."""
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-payment")

        results = reconcile(store)
        assert len(results) == 1
        r = results[0]
        assert r.status == FlowStatus.UNRECONCILED
        assert r.from_entity == "Payment"
        assert r.to_entity == "Invoice"
        assert r.flow_type == "dependency"

    def test_unreconciled_names_both_endpoints(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "event-emit", owner="agent-payment")
        results = reconcile(store)
        r = results[0]
        assert "Payment" in (r.from_entity, r.to_entity)
        assert "Invoice" in (r.from_entity, r.to_entity)

    def test_no_flows_means_empty_results(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        results = reconcile(store)
        assert results == []

    def test_unreconciled_when_to_entity_missing_from_store(self, tmp_path: Path) -> None:
        """Assert a flow to an entity that has no file at all → UNRECONCILED."""
        store = EntityStore(tmp_path)
        store.create_entity("Payment", owner="agent-payment")
        # "Warehouse" entity doesn't exist
        assert_flow(store, "Payment", "Warehouse", "command", owner="agent-payment")
        results = reconcile(store)
        assert results[0].status == FlowStatus.UNRECONCILED
        assert results[0].to_entity == "Warehouse"


# ---------------------------------------------------------------------------
# reconcile — RECONCILED
# ---------------------------------------------------------------------------


class TestReconcileReconciled:
    def test_both_assert_same_flow_is_reconciled(self, tmp_path: Path) -> None:
        """Both Payment and Invoice assert the same (from, to, type) → RECONCILED."""
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-payment")
        assert_flow(
            store, "Payment", "Invoice", "dependency", owner="agent-invoice", stance="corroborate"
        )

        results = reconcile(store)
        assert len(results) == 1
        assert results[0].status == FlowStatus.RECONCILED

    def test_assert_plus_corroborate_is_reconciled(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(
            store, "Payment", "Invoice", "event-consume", owner="agent-payment", stance="assert"
        )
        assert_flow(
            store,
            "Payment",
            "Invoice",
            "event-consume",
            owner="agent-invoice",
            stance="corroborate",
        )
        results = reconcile(store)
        assert results[0].status == FlowStatus.RECONCILED

    def test_reconciled_result_has_correct_endpoints(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "foreign-write", owner="agent-payment")
        assert_flow(
            store,
            "Payment",
            "Invoice",
            "foreign-write",
            owner="agent-invoice",
            stance="corroborate",
        )
        r = reconcile(store)[0]
        assert r.from_entity == "Payment"
        assert r.to_entity == "Invoice"
        assert r.flow_type == "foreign-write"

    def test_multiple_flows_reconciled_independently(self, tmp_path: Path) -> None:
        """Two flows: first reconciled, second unreconciled."""
        store = _make_store(tmp_path)
        # Flow 1: both sides agree
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-payment")
        assert_flow(
            store, "Payment", "Invoice", "dependency", owner="agent-invoice", stance="corroborate"
        )
        # Flow 2: only Payment side
        assert_flow(store, "Payment", "Invoice", "event-emit", owner="agent-payment")

        results = reconcile(store)
        statuses = {(r.flow_type, r.status) for r in results}
        assert ("dependency", FlowStatus.RECONCILED) in statuses
        assert ("event-emit", FlowStatus.UNRECONCILED) in statuses


# ---------------------------------------------------------------------------
# reconcile — CONTESTED
# ---------------------------------------------------------------------------


class TestReconcileContested:
    def test_assert_and_deny_is_contested(self, tmp_path: Path) -> None:
        """Payment asserts; Invoice explicitly denies → CONTESTED."""
        store = _make_store(tmp_path)
        assert_flow(
            store, "Payment", "Invoice", "dependency", owner="agent-payment", stance="assert"
        )
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-invoice", stance="deny")

        results = reconcile(store)
        assert len(results) == 1
        r = results[0]
        assert r.status == FlowStatus.CONTESTED
        assert r.from_entity == "Payment"
        assert r.to_entity == "Invoice"

    def test_contested_names_both_endpoints(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "command", owner="agent-payment", stance="assert")
        assert_flow(store, "Payment", "Invoice", "command", owner="agent-invoice", stance="deny")
        r = reconcile(store)[0]
        assert "Payment" in (r.from_entity, r.to_entity)
        assert "Invoice" in (r.from_entity, r.to_entity)

    def test_corroborate_and_deny_is_contested(self, tmp_path: Path) -> None:
        """Corroborate from one side but deny from the other is still CONTESTED."""
        store = _make_store(tmp_path)
        assert_flow(
            store,
            "Payment",
            "Invoice",
            "foreign-write",
            owner="agent-payment",
            stance="corroborate",
        )
        assert_flow(
            store, "Payment", "Invoice", "foreign-write", owner="agent-invoice", stance="deny"
        )
        results = reconcile(store)
        assert results[0].status == FlowStatus.CONTESTED


# ---------------------------------------------------------------------------
# reconcile — no shared file written
# ---------------------------------------------------------------------------


class TestReconcileNoSharedWrite:
    def test_reconcile_writes_no_flows_jsonl(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-payment")
        reconcile(store)
        # No .dominion/flows.jsonl (or any file outside entity files) should exist
        dominion_dir = tmp_path / ".dominion"
        written = [p for p in dominion_dir.rglob("*") if p.is_file()]
        entity_files = {
            (tmp_path / ".dominion" / "entities" / "Payment.json"),
            (tmp_path / ".dominion" / "entities" / "Invoice.json"),
        }
        extras = set(written) - entity_files
        assert extras == set(), f"reconcile wrote unexpected files: {extras}"

    def test_reconcile_is_pure_read(self, tmp_path: Path) -> None:
        """Calling reconcile twice returns the same results (idempotent, no side-effects)."""
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-payment")
        r1 = reconcile(store)
        r2 = reconcile(store)
        assert len(r1) == len(r2)
        assert r1[0].status == r2[0].status


# ---------------------------------------------------------------------------
# FlowResult shape (consumed by t10 CLI)
# ---------------------------------------------------------------------------


class TestFlowResultShape:
    def test_flow_result_has_required_attributes(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-payment")
        r = reconcile(store)[0]
        # These attributes must be present for downstream t10 CLI consumption
        assert hasattr(r, "status")
        assert hasattr(r, "from_entity")
        assert hasattr(r, "to_entity")
        assert hasattr(r, "flow_type")

    def test_flow_result_to_dict(self, tmp_path: Path) -> None:
        store = _make_store(tmp_path)
        assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-payment")
        r = reconcile(store)[0]
        d = r.to_dict()
        assert d["status"] == FlowStatus.UNRECONCILED.value
        assert d["from_entity"] == "Payment"
        assert d["to_entity"] == "Invoice"
        assert d["flow_type"] == "dependency"
