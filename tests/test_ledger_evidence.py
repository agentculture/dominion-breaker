"""Tests for dominion_breaker.ledger.evidence — Evidence model + provenance validation.

TDD: these tests were written first, before the implementation.

Field schema (confirmed in this file, downstream tasks consume this):
  source_path : str  — repo-relative or absolute path to the source file
  commit      : str  — full or short commit hash (supplied by callers, not derived here)
  commit_date : str  — ISO 8601 date string, e.g. "2026-05-26"
  lines       : str  — line range, e.g. "120-188" (empty string = whole file)
  confidence  : str  — one of "high" | "medium" | "low"
  reason      : str  — human-readable rationale (may be empty)
  claim_id    : str  — optional claim reference; defaults to ""
"""

from __future__ import annotations

import pytest

from dominion_breaker.ledger.evidence import Evidence, EvidenceError

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_VALID_KWARGS: dict[str, str] = {
    "source_path": "src/payments/processor.py",
    "commit": "abc1234",
    "commit_date": "2026-05-26",
    "lines": "10-50",
    "confidence": "high",
    "reason": "Core payment logic lives here.",
}


def _make(**overrides: str) -> Evidence:
    """Return a valid Evidence with optional field overrides."""
    kwargs = {**_VALID_KWARGS, **overrides}
    return Evidence(**kwargs)


# ---------------------------------------------------------------------------
# Happy-path: construction + round-trip
# ---------------------------------------------------------------------------


def test_valid_evidence_constructs() -> None:
    """A fully-specified Evidence record constructs without error."""
    e = _make()
    assert e.source_path == "src/payments/processor.py"
    assert e.commit == "abc1234"
    assert e.commit_date == "2026-05-26"
    assert e.lines == "10-50"
    assert e.confidence == "high"
    assert e.reason == "Core payment logic lives here."


def test_optional_claim_id_defaults_to_empty() -> None:
    """claim_id is optional and defaults to an empty string."""
    e = _make()
    assert e.claim_id == ""


def test_explicit_claim_id_stored() -> None:
    """An explicitly supplied claim_id is stored."""
    e = _make(claim_id="CLAIM-42")
    assert e.claim_id == "CLAIM-42"


def test_to_dict_returns_flat_json_serializable_dict() -> None:
    """to_dict() returns a plain dict with no nested objects."""
    import json

    e = _make(claim_id="C1")
    d = e.to_dict()
    assert isinstance(d, dict)
    # Must be JSON-serializable (raises if not)
    serialized = json.dumps(d)
    assert serialized  # non-empty
    # All values must be plain str (flat)
    for key, value in d.items():
        assert isinstance(key, str), f"key {key!r} is not a str"
        assert isinstance(value, str), f"value for {key!r} is not a str"


def test_to_dict_contains_all_fields() -> None:
    """to_dict() includes every declared field."""
    e = _make(claim_id="C2")
    d = e.to_dict()
    expected_keys = {
        "source_path",
        "commit",
        "commit_date",
        "lines",
        "confidence",
        "reason",
        "claim_id",
    }
    assert expected_keys == set(d.keys())


def test_round_trip() -> None:
    """from_dict(to_dict(e)) == e for a fully-specified record."""
    e = _make(claim_id="RT-1")
    assert Evidence.from_dict(e.to_dict()) == e


def test_round_trip_without_claim_id() -> None:
    """Round-trip works when claim_id is absent from the dict (treated as empty)."""
    e = _make()
    d = e.to_dict()
    # Remove claim_id to simulate a dict that omits it
    d.pop("claim_id")
    e2 = Evidence.from_dict(d)
    assert e2.claim_id == ""
    assert e2 == e  # both have claim_id == ""


def test_all_confidence_values_accepted() -> None:
    """All three legal confidence values construct without error."""
    for conf in ("high", "medium", "low"):
        e = _make(confidence=conf)
        assert e.confidence == conf


# ---------------------------------------------------------------------------
# Validation: missing / blank required fields raise EvidenceError
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "missing_field",
    ["source_path", "commit", "commit_date", "confidence"],
)
def test_missing_required_field_raises(missing_field: str) -> None:
    """Omitting any required field during construction raises EvidenceError."""
    kwargs = {k: v for k, v in _VALID_KWARGS.items() if k != missing_field}
    with pytest.raises(EvidenceError):
        Evidence(**kwargs)


@pytest.mark.parametrize(
    "blank_field",
    ["source_path", "commit", "commit_date", "confidence"],
)
def test_blank_required_field_raises(blank_field: str) -> None:
    """A blank (empty string) required field raises EvidenceError."""
    with pytest.raises(EvidenceError):
        _make(**{blank_field: ""})


@pytest.mark.parametrize(
    "whitespace_field",
    ["source_path", "commit", "commit_date", "confidence"],
)
def test_whitespace_only_required_field_raises(whitespace_field: str) -> None:
    """A whitespace-only required field raises EvidenceError."""
    with pytest.raises(EvidenceError):
        _make(**{whitespace_field: "   "})


# ---------------------------------------------------------------------------
# Validation: invalid confidence value raises EvidenceError
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_confidence",
    ["High", "HIGH", "MEDIUM", "LOW", "unknown", "certain", "maybe", "1", ""],
)
def test_invalid_confidence_raises(bad_confidence: str) -> None:
    """Any confidence value outside {high, medium, low} raises EvidenceError."""
    with pytest.raises(EvidenceError):
        _make(confidence=bad_confidence)


# ---------------------------------------------------------------------------
# from_dict: missing required field raises EvidenceError
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "missing_field",
    ["source_path", "commit", "commit_date", "confidence"],
)
def test_from_dict_missing_required_field_raises(missing_field: str) -> None:
    """from_dict() with a missing required field raises EvidenceError."""
    d = {**_VALID_KWARGS}
    del d[missing_field]
    with pytest.raises(EvidenceError):
        Evidence.from_dict(d)
