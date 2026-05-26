"""Evidence record — the core atomic unit of the dominion-breaker ledger.

Every boundary claim MUST carry provenance: where in the source, which
commit captured it, when, and how confident the claimant is. This module
defines that record and enforces completeness on construction.

Design constraints (NON-NEGOTIABLE):
- Zero third-party runtime deps; stdlib only.
- No LLM calls, no network. Deterministic ledger logic only.
- ``commit`` and ``commit_date`` are SUPPLIED by callers (e.g. via ``git log``
  or an agent that wraps git). This module never invokes git itself.

Schema (flat, JSON-serializable — cite/agenda-compatible):
  source_path : str — repo-relative or absolute path to the source file
  commit      : str — full or short commit hash
  commit_date : str — ISO 8601 date string, e.g. "2026-05-26"
  lines       : str — line range, e.g. "120-188" (empty string = whole file)
  confidence  : str — one of "high" | "medium" | "low"
  reason      : str — human-readable rationale (may be empty)
  claim_id    : str — optional reference to a parent claim (defaults to "")
"""

from __future__ import annotations

from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------

#: The full set of accepted confidence labels (case-sensitive, lower-case).
CONFIDENCE_VALUES: frozenset[str] = frozenset({"high", "medium", "low"})

#: Fields that MUST be non-blank for a record to be valid.
_REQUIRED_FIELDS: tuple[str, ...] = ("source_path", "commit", "commit_date", "confidence")


# ---------------------------------------------------------------------------
# Error type
# ---------------------------------------------------------------------------


class EvidenceError(Exception):
    """Raised when an Evidence record is missing or has invalid provenance fields.

    Kept separate from :class:`dominion_breaker.cli._errors.CliError` so that
    the ledger layer has no dependency on CLI concerns. CLI commands should
    catch ``EvidenceError`` and translate it to a ``CliError`` at the boundary.
    """


# ---------------------------------------------------------------------------
# Evidence dataclass
# ---------------------------------------------------------------------------


@dataclass
class Evidence:
    """An immutable provenance record attached to a single boundary claim.

    Validation runs in ``__post_init__`` so construction and validation are
    one step: if you hold an ``Evidence`` object, it is valid.

    Parameters
    ----------
    source_path:
        Path to the source file that supports the claim (repo-relative or
        absolute). Must be non-blank.
    commit:
        The VCS commit hash (full or abbreviated) at which the evidence was
        recorded. Must be non-blank.
    commit_date:
        ISO 8601 date string (e.g. ``"2026-05-26"``) supplied by the caller.
        Must be non-blank.
    lines:
        Line range covered, e.g. ``"120-188"`` or ``""`` for a whole-file
        claim. Optional — defaults to ``""``.
    confidence:
        One of ``"high"``, ``"medium"``, or ``"low"``. Must match exactly
        (lower-case); any other value raises :exc:`EvidenceError`.
    reason:
        Human-readable rationale. Optional — defaults to ``""``.
    claim_id:
        Optional reference to a parent claim in the ledger. Defaults to
        ``""``.
    """

    source_path: str = ""
    commit: str = ""
    commit_date: str = ""
    confidence: str = ""
    lines: str = ""
    reason: str = ""
    claim_id: str = ""

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        """Raise :exc:`EvidenceError` if any required field is missing/blank
        or if ``confidence`` is not in ``CONFIDENCE_VALUES``.

        Called automatically on construction (via ``__post_init__``). You may
        also call it explicitly after mutating a record (though mutating
        :class:`Evidence` is discouraged — treat it as effectively immutable).
        """
        for fname in _REQUIRED_FIELDS:
            value: str = getattr(self, fname)
            if not value or not value.strip():
                raise EvidenceError(
                    f"Evidence.{fname} must be a non-blank string; got {value!r}."
                )
        if self.confidence not in CONFIDENCE_VALUES:
            raise EvidenceError(
                f"Evidence.confidence must be one of {sorted(CONFIDENCE_VALUES)!r}; "
                f"got {self.confidence!r}."
            )

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------

    def to_dict(self) -> dict[str, str]:
        """Return a flat, JSON-serializable ``dict[str, str]``.

        All values are plain strings. The dict is cite/agenda-compatible and
        round-trips through :meth:`from_dict`.
        """
        return {
            "source_path": self.source_path,
            "commit": self.commit,
            "commit_date": self.commit_date,
            "lines": self.lines,
            "confidence": self.confidence,
            "reason": self.reason,
            "claim_id": self.claim_id,
        }

    @classmethod
    def from_dict(cls, d: dict[str, str]) -> Evidence:
        """Construct an :class:`Evidence` from a flat dict.

        Missing optional fields (``lines``, ``reason``, ``claim_id``) default
        to ``""``. Missing required fields cause :exc:`EvidenceError` to be
        raised (validation runs in ``__post_init__``).

        The method intentionally does NOT pre-validate required keys — it lets
        ``__post_init__`` raise with a consistent message for any missing or
        blank field.
        """
        return cls(
            source_path=d.get("source_path", ""),
            commit=d.get("commit", ""),
            commit_date=d.get("commit_date", ""),
            lines=d.get("lines", ""),
            confidence=d.get("confidence", ""),
            reason=d.get("reason", ""),
            claim_id=d.get("claim_id", ""),
        )
