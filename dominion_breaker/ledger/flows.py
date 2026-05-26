"""Flow model and read-time reconciliation for dominion-breaker.

A *flow* captures a directed relationship between two domain entities —
e.g. "Payment depends on Invoice" or "OrderService emits an event consumed
by NotificationService".  Flows are NOT stored in a shared file; each entity
stores only the flows it *knows about* in its own ``<Entity>.json`` file
under a ``"flows"`` list.  ``reconcile()`` reads every entity file and
cross-checks asserted flows at call-time, writing nothing.

Flow entry shape (stored inside the asserting entity's ``"flows"`` list)
-----------------------------------------------------------------------
::

    {
        "from":     "<entity-name>",   # source of the flow
        "to":       "<entity-name>",   # target of the flow
        "type":     "<flow-type>",     # see FLOW_TYPES
        "stance":   "<stance>",        # see STANCES
        "evidence": { ... } | null     # optional Evidence dict, or absent/null
    }

Flow types (``FLOW_TYPES``)
---------------------------
  dependency     — static import / call dependency
  foreign-write  — entity A writes into entity B's data
  event-emit     — entity A emits an event
  event-consume  — entity A consumes an event
  command        — entity A sends a command to entity B

Stances (``STANCES``)
---------------------
  assert       — this entity is claiming the flow exists
  corroborate  — this entity confirms a flow asserted by the other side
  deny         — this entity explicitly denies the flow exists

Reconciliation logic
--------------------
For every flow entry with stance ``"assert"`` or ``"corroborate"`` found in
*any* entity file:

1. Check the *other* endpoint's file for a matching ``(from, to, type)`` entry.
2. If the counterpart has ``"corroborate"`` or ``"assert"`` → **RECONCILED**.
3. If the counterpart has ``"deny"`` → **CONTESTED**.
4. If the counterpart has no matching entry (or its file doesn't exist) → **UNRECONCILED**.

Deduplification: a ``(from, to, type)`` triple is reconciled at most once;
duplicate assertions on the same triple are folded.

Design constraints (NON-NEGOTIABLE)
------------------------------------
- Stdlib only.  Zero third-party runtime deps.
- No LLM calls, no network.  Pure deterministic ledger logic.
- ``reconcile`` is a pure read — it writes NO files.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from dominion_breaker.ledger.store import EntityStore

# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------

#: Valid flow types.
FLOW_TYPES: frozenset[str] = frozenset(
    {"dependency", "foreign-write", "event-emit", "event-consume", "command"}
)

#: Valid stance values.
STANCES: frozenset[str] = frozenset({"assert", "corroborate", "deny"})

#: Stances that count as "positive" (i.e. the endpoint acknowledges the flow).
_POSITIVE_STANCES: frozenset[str] = frozenset({"assert", "corroborate"})


# ---------------------------------------------------------------------------
# FlowStatus enum
# ---------------------------------------------------------------------------


class FlowStatus(str, Enum):
    """The reconciliation status of a (from, to, type) flow triple.

    ``str`` mixin makes the value JSON-serializable via ``value`` without extra
    conversion (e.g. ``FlowStatus.RECONCILED.value == "reconciled"``).
    """

    RECONCILED = "reconciled"
    UNRECONCILED = "unreconciled"
    CONTESTED = "contested"


# ---------------------------------------------------------------------------
# FlowResult — the unit consumed by the t10 CLI
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FlowResult:
    """The outcome of reconciling a single (from_entity, to_entity, flow_type) triple.

    Attributes
    ----------
    status:
        One of :attr:`FlowStatus.RECONCILED`, :attr:`FlowStatus.UNRECONCILED`,
        or :attr:`FlowStatus.CONTESTED`.
    from_entity:
        The source entity of the flow.
    to_entity:
        The target entity of the flow.
    flow_type:
        One of the values in ``FLOW_TYPES``.
    """

    status: FlowStatus
    from_entity: str
    to_entity: str
    flow_type: str

    def to_dict(self) -> dict[str, str]:
        """Return a flat, JSON-serializable ``dict[str, str]``.

        The ``status`` value is the enum's string value (e.g. ``"reconciled"``),
        not the enum member name, so it round-trips through JSON without extra
        handling.
        """
        return {
            "status": self.status.value,
            "from_entity": self.from_entity,
            "to_entity": self.to_entity,
            "flow_type": self.flow_type,
        }


# ---------------------------------------------------------------------------
# assert_flow — write a flow entry into the owner's entity file
# ---------------------------------------------------------------------------


def assert_flow(
    store: EntityStore,
    from_entity: str,
    to_entity: str,
    flow_type: str,
    owner: str,
    stance: str = "assert",
    evidence: dict[str, Any] | None = None,
) -> None:
    """Write a flow entry into ``owner``'s entity file via ``store``.

    The entry is appended to the ``"flows"`` list inside the entity file that
    ``owner`` controls.  Which entity that is depends on which of
    ``from_entity`` / ``to_entity`` the caller owns.  The constraint is simply
    that ``owner`` must be the registered owner of the entity file being
    written — :class:`~dominion_breaker.ledger.store.OwnershipError` is raised
    if not (delegated to :meth:`~dominion_breaker.ledger.store.EntityStore.add_claim`).

    The entity receiving the flow entry is the one *owned by* ``owner``.  To
    keep the API simple, the caller passes ``owner`` and the store enforces that
    only the owning agent appends to its own file — i.e. if Payment-agent owns
    "Payment", it calls ``assert_flow(..., owner="agent-payment")`` to write
    into Payment's file regardless of whether Payment is the ``from`` or ``to``.

    Parameters
    ----------
    store:
        An :class:`~dominion_breaker.ledger.store.EntityStore` rooted at the
        project's ``.dominion`` directory.
    from_entity:
        Name of the entity that is the *source* of the flow.
    to_entity:
        Name of the entity that is the *target* of the flow.
    flow_type:
        Must be one of ``FLOW_TYPES``
        (``dependency``, ``foreign-write``, ``event-emit``,
        ``event-consume``, ``command``).
    owner:
        The agent writing this entry; must match the registered owner of the
        entity file being written.
    stance:
        One of ``"assert"`` (default), ``"corroborate"``, or ``"deny"``.
    evidence:
        Optional provenance dict (e.g. produced by
        :meth:`~dominion_breaker.ledger.evidence.Evidence.to_dict`).
        If ``None``, the ``"evidence"`` key is stored as ``null``.

    Raises
    ------
    ValueError
        If ``flow_type`` or ``stance`` are not in their respective valid sets.
    OwnershipError
        If ``owner`` does not match the registered owner of the target entity
        file.
    """
    if flow_type not in FLOW_TYPES:
        raise ValueError(
            f"flow_type {flow_type!r} is not valid; must be one of {sorted(FLOW_TYPES)}"
        )
    if stance not in STANCES:
        raise ValueError(
            f"stance {stance!r} is not valid; must be one of {sorted(STANCES)}"
        )

    # Determine which entity file to write into: the one the owner controls.
    # We discover this by checking which of from_entity / to_entity the owner
    # actually owns.  We try the entity whose name the owner is *more likely*
    # to control by attempting both; the store enforces ownership.
    #
    # Simpler rule: the caller indicates intent by passing `owner`; the store
    # will raise OwnershipError if the owner doesn't match.  We need to pick
    # ONE entity file to write to.  Convention: the flow entry is written into
    # the file of the entity that is registered under `owner`.  We resolve this
    # by checking both candidates and writing to whichever file the owner
    # controls.  If neither (or both) are owned by `owner`, let the store raise.
    #
    # In practice this means: find the entity whose registered owner == owner.
    target_entity = _resolve_owning_entity(store, owner, from_entity, to_entity)

    flow_entry: dict[str, Any] = {
        "from": from_entity,
        "to": to_entity,
        "type": flow_type,
        "stance": stance,
        "evidence": evidence,
    }

    # We store flows as a separate top-level key ("flows") rather than inside
    # "claims" to keep flow-graph data cleanly separated from domain claims.
    # EntityStore.add_claim puts things into "claims", so we use a direct
    # read-modify-write via the store's own atomic path.
    #
    # We rely on the same ownership enforcement by re-using add_claim on a
    # sentinel "flow" claim — but that would mix concerns.  Instead we call a
    # private helper that mirrors the store's atomic write but targets "flows".
    _append_flow(store, target_entity, owner, flow_entry)


def _resolve_owning_entity(
    store: EntityStore, owner: str, from_entity: str, to_entity: str
) -> str:
    """Return the name of whichever entity (from_entity or to_entity) is owned by ``owner``.

    If both are owned by ``owner`` (unusual but possible in tests), return
    ``from_entity``.  If neither exists yet, return ``from_entity`` (let the
    store auto-create it for ``owner`` on first write).
    """
    for candidate in (from_entity, to_entity):
        try:
            data = store.read_entity(candidate)
            if data["owner"] == owner:
                return candidate
        except KeyError:
            continue
    # Neither entity file exists yet — default to from_entity; the store's
    # add_claim will auto-create it for owner.
    return from_entity


def _append_flow(
    store: EntityStore, entity: str, owner: str, flow_entry: dict[str, Any]
) -> None:
    """Atomically append ``flow_entry`` to the ``"flows"`` list of ``entity``'s file.

    Mirrors :meth:`~dominion_breaker.ledger.store.EntityStore.add_claim` but
    targets the top-level ``"flows"`` key.  Ownership is enforced by reading
    the current file and comparing owners before writing.

    Uses the store's internal ``_entity_path``, ``_read_raw``, and
    ``_atomic_write`` helpers via the public ``read_entity`` / filesystem path.
    We write directly so we don't conflate flows with claims.
    """
    import json
    import os
    import tempfile

    path = store._entity_path(entity)  # noqa: SLF001 — deliberate internal access
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if data["owner"] != owner:
            from dominion_breaker.ledger.store import OwnershipError
            raise OwnershipError(
                f"entity {entity!r} is owned by {data['owner']!r}, "
                f"not {owner!r}; only the owner may write it"
            )
    else:
        data = {"entity": entity, "owner": owner, "claims": []}

    flows: list[dict[str, Any]] = data.setdefault("flows", [])
    flows.append(flow_entry)

    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(dir=directory, prefix=f".{path.stem}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


# ---------------------------------------------------------------------------
# reconcile — read every entity file, cross-check flows, return results
# ---------------------------------------------------------------------------


def reconcile(store: EntityStore) -> list[FlowResult]:
    """Read every entity file and return per-flow reconciliation results.

    This function is a **pure read** — it writes nothing.  It may be called
    concurrently by multiple agents; each call observes the ledger at a single
    point in time (no cross-read atomicity guarantee, but each individual file
    read is atomic thanks to the store's ``os.replace`` write discipline).

    Algorithm
    ---------
    1. Load every entity file from the store.
    2. Collect all ``(from, to, type)`` triples that have a *positive* stance
       (``"assert"`` or ``"corroborate"``) from at least one side.
    3. For each unique triple, look in the *other* endpoint's flows list:
       - Any matching entry with ``"deny"`` stance → **CONTESTED**.
       - Any matching entry with ``"assert"`` or ``"corroborate"`` stance
         → **RECONCILED**.
       - No matching entry → **UNRECONCILED**.
    4. Return a deduplicated list (one :class:`FlowResult` per unique triple).

    Parameters
    ----------
    store:
        An :class:`~dominion_breaker.ledger.store.EntityStore` pointing at the
        same project root as the writers.

    Returns
    -------
    list[FlowResult]
        One entry per unique ``(from_entity, to_entity, flow_type)`` triple
        that appears with a positive stance anywhere in the ledger.  The list
        is sorted by ``(from_entity, to_entity, flow_type)`` for determinism.
    """
    # Step 1: load all entity data.
    entity_names = store.list_entities()
    entity_data: dict[str, dict[str, Any]] = {}
    for name in entity_names:
        entity_data[name] = store.read_entity(name)

    # Step 2: build an index of flows keyed by (from, to, type) → {entity_name: stance}.
    # For each entity, gather its flows list and record the stance each entity
    # has declared for each triple.
    #
    # index[(from, to, type)][entity_name] = stance
    FlowKey = tuple[str, str, str]
    index: dict[FlowKey, dict[str, str]] = {}

    for entity_name, data in entity_data.items():
        for flow in data.get("flows", []):
            key: FlowKey = (flow["from"], flow["to"], flow["type"])
            if key not in index:
                index[key] = {}
            # If an entity has multiple entries for the same triple, last one wins
            # (callers should not do this, but we handle it gracefully).
            index[key][entity_name] = flow["stance"]

    # Step 3: for every triple that has at least one positive stance, reconcile.
    results: list[FlowResult] = []

    for key, stances_by_entity in sorted(index.items()):
        from_e, to_e, ftype = key

        # Collect all unique stances across ALL entities that mentioned this triple.
        all_stances = set(stances_by_entity.values())

        # Is there *any* positive stance at all?  (If all are "deny", skip —
        # a mutual deny is not something we need to report.)
        has_positive = bool(all_stances & _POSITIVE_STANCES)
        if not has_positive:
            continue

        has_deny = "deny" in all_stances

        if has_deny and has_positive:
            status = FlowStatus.CONTESTED
        elif _is_corroborated(stances_by_entity, from_e, to_e):
            status = FlowStatus.RECONCILED
        else:
            status = FlowStatus.UNRECONCILED

        results.append(
            FlowResult(
                status=status,
                from_entity=from_e,
                to_entity=to_e,
                flow_type=ftype,
            )
        )

    return results


def _is_corroborated(
    stances_by_entity: dict[str, str],
    from_entity: str,
    to_entity: str,
) -> bool:
    """Return True if BOTH endpoints have a positive stance for this flow.

    An endpoint is the entity whose name matches ``from_entity`` OR
    ``to_entity``.  Any entity whose name is neither (a third-party observer)
    is ignored for reconciliation purposes.

    Both endpoints must be present with a positive stance.
    """
    from_stance = stances_by_entity.get(from_entity, "")
    to_stance = stances_by_entity.get(to_entity, "")
    return from_stance in _POSITIVE_STANCES and to_stance in _POSITIVE_STANCES
