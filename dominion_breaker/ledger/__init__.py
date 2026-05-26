"""dominion-breaker ledger: per-entity evidence, claims, and leases.

The ledger is the deterministic, file-based source of truth for a
decomposition. Each entity owns its own file under ``.dominion/entities/`` and
its own ``O_EXCL`` lease under ``.dominion/leases/``; no file is written by more
than one agent, so concurrency safety is structural rather than lock-based.
"""

from __future__ import annotations

from dominion_breaker.ledger.evidence import Evidence, EvidenceError
from dominion_breaker.ledger.lease import LeaseError, LeaseManager
from dominion_breaker.ledger.store import EntityStore, OwnershipError

__all__ = [
    "Evidence",
    "EvidenceError",
    "EntityStore",
    "OwnershipError",
    "LeaseManager",
    "LeaseError",
]
