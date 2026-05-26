"""Tests for the per-entity report and aggregate decomposition roadmap.

TDD: these tests are written BEFORE the implementation.

Coverage targets
----------------
* render_entity(store, entity) → markdown str
  - contains claim text and the citation line (source@commit:lines confidence)
  - contains the extraction recommendation line
  - reflects updated claims on re-render (no stale cache)

* render_roadmap(store) → markdown str
  - lists all entities
  - groups flows by reconcile status (reconciled / unreconciled / contested)
  - returns a simple deterministic module extraction ordering

All tests use tmp_path + EntityStore; no shared files are written.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dominion_breaker.ledger.evidence import Evidence
from dominion_breaker.ledger.flows import assert_flow
from dominion_breaker.ledger.store import EntityStore
from dominion_breaker.report.render import render_entity, render_roadmap

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_evidence(
    source_path: str = "src/payment.py",
    commit: str = "abc1234",
    commit_date: str = "2026-05-27",
    lines: str = "10-50",
    confidence: str = "high",
    reason: str = "Core payment domain logic",
) -> dict:
    return Evidence(
        source_path=source_path,
        commit=commit,
        commit_date=commit_date,
        lines=lines,
        confidence=confidence,
        reason=reason,
    ).to_dict()


def _make_store_single(tmp_path: Path) -> EntityStore:
    """One entity 'Payment' with a single claim carrying evidence."""
    store = EntityStore(tmp_path)
    store.create_entity("Payment", owner="agent-payment")
    store.add_claim(
        "Payment",
        {
            "type": "boundary",
            "text": "Payment handles all charge authorisations",
            "evidence": _make_evidence(),
        },
        owner="agent-payment",
    )
    return store


def _make_store_two_entities(tmp_path: Path) -> EntityStore:
    """Two entities with a cross-entity flow (unreconciled — only one side asserts)."""
    store = EntityStore(tmp_path)
    store.create_entity("Payment", owner="agent-payment")
    store.create_entity("Invoice", owner="agent-invoice")

    store.add_claim(
        "Payment",
        {
            "type": "boundary",
            "text": "Payment handles all charge authorisations",
            "evidence": _make_evidence(),
        },
        owner="agent-payment",
    )
    store.add_claim(
        "Invoice",
        {
            "type": "boundary",
            "text": "Invoice owns the billing record lifecycle",
            "evidence": _make_evidence(
                source_path="src/invoice.py",
                commit="def5678",
                lines="1-30",
                confidence="medium",
                reason="Invoice domain",
            ),
        },
        owner="agent-invoice",
    )
    # One-sided flow: Payment → Invoice (only Payment asserts, Invoice silent)
    assert_flow(
        store,
        from_entity="Payment",
        to_entity="Invoice",
        flow_type="dependency",
        owner="agent-payment",
        stance="assert",
    )
    return store


def _make_store_reconciled_flow(tmp_path: Path) -> EntityStore:
    """Two entities with a fully reconciled cross-entity flow (both sides assert)."""
    store = EntityStore(tmp_path)
    store.create_entity("Payment", owner="agent-payment")
    store.create_entity("Invoice", owner="agent-invoice")

    store.add_claim(
        "Payment",
        {
            "type": "boundary",
            "text": "Payment handles all charge authorisations",
            "evidence": _make_evidence(),
        },
        owner="agent-payment",
    )
    store.add_claim(
        "Invoice",
        {
            "type": "boundary",
            "text": "Invoice owns the billing record lifecycle",
            "evidence": _make_evidence(
                source_path="src/invoice.py",
                commit="def5678",
                lines="1-30",
                confidence="medium",
                reason="Invoice domain",
            ),
        },
        owner="agent-invoice",
    )
    assert_flow(
        store,
        from_entity="Payment",
        to_entity="Invoice",
        flow_type="dependency",
        owner="agent-payment",
        stance="assert",
    )
    assert_flow(
        store,
        from_entity="Payment",
        to_entity="Invoice",
        flow_type="dependency",
        owner="agent-invoice",
        stance="corroborate",
    )
    return store


# ---------------------------------------------------------------------------
# render_entity — basic structure
# ---------------------------------------------------------------------------


class TestRenderEntityStructure:
    def test_returns_string(self, tmp_path: Path) -> None:
        store = _make_store_single(tmp_path)
        result = render_entity(store, "Payment")
        assert isinstance(result, str)

    def test_contains_entity_name_heading(self, tmp_path: Path) -> None:
        store = _make_store_single(tmp_path)
        result = render_entity(store, "Payment")
        assert "Payment" in result

    def test_unknown_entity_raises_key_error(self, tmp_path: Path) -> None:
        store = EntityStore(tmp_path)
        with pytest.raises(KeyError):
            render_entity(store, "Nonexistent")


# ---------------------------------------------------------------------------
# render_entity — claims and citations
# ---------------------------------------------------------------------------


class TestRenderEntityClaims:
    def test_claim_text_appears_in_output(self, tmp_path: Path) -> None:
        store = _make_store_single(tmp_path)
        result = render_entity(store, "Payment")
        assert "Payment handles all charge authorisations" in result

    def test_citation_source_at_commit_format(self, tmp_path: Path) -> None:
        """Evidence citation should appear as 'src/payment.py@abc1234:10-50'."""
        store = _make_store_single(tmp_path)
        result = render_entity(store, "Payment")
        assert "src/payment.py@abc1234:10-50" in result

    def test_citation_includes_confidence(self, tmp_path: Path) -> None:
        """Citation line must include confidence level."""
        store = _make_store_single(tmp_path)
        result = render_entity(store, "Payment")
        assert "confidence: high" in result

    def test_full_citation_format(self, tmp_path: Path) -> None:
        """Full citation: 'src/payment.py@abc1234:10-50 (2026-05-27, confidence: high)'."""
        store = _make_store_single(tmp_path)
        result = render_entity(store, "Payment")
        assert "src/payment.py@abc1234:10-50 (2026-05-27, confidence: high)" in result

    def test_citation_missing_lines_omits_colon(self, tmp_path: Path) -> None:
        """When lines is empty the citation is 'path@commit (date, confidence: ...)'."""
        store = EntityStore(tmp_path)
        store.create_entity("Widget", owner="agent-widget")
        ev = Evidence(
            source_path="src/widget.py",
            commit="aaa0001",
            commit_date="2026-05-27",
            lines="",
            confidence="low",
        )
        store.add_claim(
            "Widget",
            {"type": "boundary", "text": "Widget owns itself", "evidence": ev.to_dict()},
            owner="agent-widget",
        )
        result = render_entity(store, "Widget")
        assert "src/widget.py@aaa0001 (2026-05-27, confidence: low)" in result

    def test_multiple_claims_all_appear(self, tmp_path: Path) -> None:
        store = _make_store_single(tmp_path)
        store.add_claim(
            "Payment",
            {
                "type": "boundary",
                "text": "Payment owns the refund state machine",
                "evidence": _make_evidence(lines="200-250", confidence="medium"),
            },
            owner="agent-payment",
        )
        result = render_entity(store, "Payment")
        assert "Payment handles all charge authorisations" in result
        assert "Payment owns the refund state machine" in result


# ---------------------------------------------------------------------------
# render_entity — flows section
# ---------------------------------------------------------------------------


class TestRenderEntityFlows:
    def test_flow_dependency_appears(self, tmp_path: Path) -> None:
        store = _make_store_two_entities(tmp_path)
        result = render_entity(store, "Payment")
        assert "Invoice" in result

    def test_flow_type_appears(self, tmp_path: Path) -> None:
        store = _make_store_two_entities(tmp_path)
        result = render_entity(store, "Payment")
        assert "dependency" in result


# ---------------------------------------------------------------------------
# render_entity — extraction recommendation
# ---------------------------------------------------------------------------


class TestRenderEntityRecommendation:
    def test_recommendation_line_present(self, tmp_path: Path) -> None:
        """The report must contain an extraction recommendation."""
        store = _make_store_single(tmp_path)
        result = render_entity(store, "Payment")
        # Must contain some form of recommendation keyword
        assert "recommend" in result.lower() or "extract" in result.lower()

    def test_owner_appears_in_report(self, tmp_path: Path) -> None:
        store = _make_store_single(tmp_path)
        result = render_entity(store, "Payment")
        assert "agent-payment" in result


# ---------------------------------------------------------------------------
# render_entity — pure function / no stale cache
# ---------------------------------------------------------------------------


class TestRenderEntityNoCache:
    def test_re_render_reflects_new_claim(self, tmp_path: Path) -> None:
        """Mutate the ledger, re-render — the new claim must appear; no stale state."""
        store = _make_store_single(tmp_path)
        first = render_entity(store, "Payment")
        assert "Payment owns the vault lock" not in first

        # Add a new claim — the render is a pure function of disk state.
        store.add_claim(
            "Payment",
            {
                "type": "boundary",
                "text": "Payment owns the vault lock",
                "evidence": _make_evidence(lines="300-310", confidence="low"),
            },
            owner="agent-payment",
        )
        second = render_entity(store, "Payment")
        assert "Payment owns the vault lock" in second

    def test_first_render_unchanged_by_second(self, tmp_path: Path) -> None:
        """The first render string is not retroactively affected."""
        store = _make_store_single(tmp_path)
        first = render_entity(store, "Payment")
        store.add_claim(
            "Payment",
            {"type": "boundary", "text": "Phantom claim", "evidence": _make_evidence()},
            owner="agent-payment",
        )
        assert "Phantom claim" not in first


# ---------------------------------------------------------------------------
# render_roadmap — basic structure
# ---------------------------------------------------------------------------


class TestRenderRoadmapStructure:
    def test_returns_string(self, tmp_path: Path) -> None:
        store = _make_store_two_entities(tmp_path)
        result = render_roadmap(store)
        assert isinstance(result, str)

    def test_contains_all_entity_names(self, tmp_path: Path) -> None:
        store = _make_store_two_entities(tmp_path)
        result = render_roadmap(store)
        assert "Payment" in result
        assert "Invoice" in result

    def test_empty_store_returns_string(self, tmp_path: Path) -> None:
        store = EntityStore(tmp_path)
        result = render_roadmap(store)
        assert isinstance(result, str)


# ---------------------------------------------------------------------------
# render_roadmap — flow status grouping
# ---------------------------------------------------------------------------


class TestRenderRoadmapFlowStatus:
    def test_unreconciled_flow_status_appears(self, tmp_path: Path) -> None:
        store = _make_store_two_entities(tmp_path)
        result = render_roadmap(store)
        assert "unreconciled" in result.lower()

    def test_reconciled_flow_status_appears(self, tmp_path: Path) -> None:
        store = _make_store_reconciled_flow(tmp_path)
        result = render_roadmap(store)
        assert "reconciled" in result.lower()

    def test_contested_flow_status_appears(self, tmp_path: Path) -> None:
        """A contested flow (one side denies) must appear with 'contested' label."""
        store = EntityStore(tmp_path)
        store.create_entity("Alpha", owner="agent-alpha")
        store.create_entity("Beta", owner="agent-beta")
        store.add_claim(
            "Alpha",
            {
                "type": "boundary",
                "text": "Alpha owns alpha domain",
                "evidence": _make_evidence(source_path="src/alpha.py", commit="aaa"),
            },
            owner="agent-alpha",
        )
        store.add_claim(
            "Beta",
            {
                "type": "boundary",
                "text": "Beta owns beta domain",
                "evidence": _make_evidence(source_path="src/beta.py", commit="bbb"),
            },
            owner="agent-beta",
        )
        assert_flow(
            store,
            from_entity="Alpha",
            to_entity="Beta",
            flow_type="dependency",
            owner="agent-alpha",
            stance="assert",
        )
        assert_flow(
            store,
            from_entity="Alpha",
            to_entity="Beta",
            flow_type="dependency",
            owner="agent-beta",
            stance="deny",
        )
        result = render_roadmap(store)
        assert "contested" in result.lower()

    def test_flow_from_to_appears_in_roadmap(self, tmp_path: Path) -> None:
        store = _make_store_two_entities(tmp_path)
        result = render_roadmap(store)
        # Payment → Invoice flow should appear
        assert "Payment" in result
        assert "Invoice" in result

    def test_flow_type_appears_in_roadmap(self, tmp_path: Path) -> None:
        store = _make_store_two_entities(tmp_path)
        result = render_roadmap(store)
        assert "dependency" in result


# ---------------------------------------------------------------------------
# render_roadmap — extraction ordering
# ---------------------------------------------------------------------------


class TestRenderRoadmapOrdering:
    def test_roadmap_contains_ordering_section(self, tmp_path: Path) -> None:
        store = _make_store_two_entities(tmp_path)
        result = render_roadmap(store)
        # Some form of ordering / recommendation section must exist
        assert (
            "order" in result.lower()
            or "extract" in result.lower()
            or "recommend" in result.lower()
        )

    def test_ordering_lists_entity_names(self, tmp_path: Path) -> None:
        store = _make_store_two_entities(tmp_path)
        result = render_roadmap(store)
        # Both entities should appear somewhere in the output
        assert "Payment" in result
        assert "Invoice" in result


# ---------------------------------------------------------------------------
# render_roadmap — pure function / no stale cache
# ---------------------------------------------------------------------------


class TestRenderRoadmapNoCache:
    def test_re_render_reflects_added_entity(self, tmp_path: Path) -> None:
        store = _make_store_single(tmp_path)
        first = render_roadmap(store)
        assert "Shipping" not in first

        store.create_entity("Shipping", owner="agent-shipping")
        store.add_claim(
            "Shipping",
            {
                "type": "boundary",
                "text": "Shipping owns delivery tracking",
                "evidence": _make_evidence(source_path="src/shipping.py", commit="ccc1111"),
            },
            owner="agent-shipping",
        )
        second = render_roadmap(store)
        assert "Shipping" in second

    def test_first_roadmap_not_retroactively_changed(self, tmp_path: Path) -> None:
        store = _make_store_single(tmp_path)
        first = render_roadmap(store)
        store.create_entity("Ghost", owner="agent-ghost")
        assert "Ghost" not in first
