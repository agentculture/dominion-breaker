"""Drift detection — re-check a cited claim against a newer commit.

A boundary claim is only worth keeping if it stays VERIFIABLE as the code
moves underneath it. This subpackage takes a claim cited at
``path@commitA:Lx-y`` and classifies what happened to that anchor by
``commitB`` — using ONLY git (subprocess), with no LLM and no network.

Public API (consumed by the CLI task t11):
  * :class:`~dominion_breaker.drift.check.DriftStatus`
  * :class:`~dominion_breaker.drift.check.DriftResult`
  * :func:`~dominion_breaker.drift.check.drift_check`
  * :func:`~dominion_breaker.drift.check.drift_check_evidence`
"""

from __future__ import annotations

from dominion_breaker.drift.check import (
    DriftResult,
    DriftStatus,
    drift_check,
    drift_check_evidence,
)

__all__ = [
    "DriftStatus",
    "DriftResult",
    "drift_check",
    "drift_check_evidence",
]
