"""dominion-breaker report: deterministic markdown rendering of ledger state.

Public API
----------
render_entity(store, entity)  → per-entity markdown report
render_roadmap(store)          → aggregate decomposition view / roadmap

Both functions are pure reads that return ``str``; they write nothing.
"""

from __future__ import annotations

from dominion_breaker.report.render import render_entity, render_roadmap

__all__ = ["render_entity", "render_roadmap"]
