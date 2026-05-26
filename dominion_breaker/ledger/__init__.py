"""The dominion-breaker ledger: the shared, on-disk record of claims.

Concurrency safety here is *structural*, not lock-based: each domain entity
owns its own file under ``.dominion/entities/`` and only that entity's owning
agent ever writes it, so no two agents contend for the same file.

This package ``__init__`` intentionally stays import-free of its own
submodules to keep them independently loadable (and to let parallel tasks land
sibling modules without import-order coupling). Import what you need directly,
e.g. ``from dominion_breaker.ledger.store import EntityStore``.
"""

from __future__ import annotations
