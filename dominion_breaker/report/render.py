"""Deterministic markdown rendering of per-entity reports and the aggregate roadmap.

Design constraints (NON-NEGOTIABLE):
- Pure string-building functions; stdlib only.
- No file writes; no LLM calls; no network.
- Every call re-reads the ledger from disk — no in-process cache.
  The render is therefore a pure function of current ledger state; re-running
  after a claim changes reflects the change immediately.

Public API
----------
render_entity(store, entity) → str
    Per-entity markdown report including: owned claims with evidence citations,
    declared flows (dependencies), and an extraction recommendation line.

render_roadmap(store) → str
    Aggregate decomposition view: candidate entities, flows grouped by
    reconciliation status, and a simple deterministic module-extraction ordering.

Evidence citation format
------------------------
    <source_path>@<commit>:<lines> (<commit_date>, confidence: <confidence>)

``lines`` (the colon + range) and ``commit_date`` are each omitted when blank,
e.g. a whole-file claim with no date: ``<source_path>@<commit> (confidence: …)``.
"""

from __future__ import annotations

from dominion_breaker.ledger.flows import FlowStatus, reconcile
from dominion_breaker.ledger.store import EntityStore

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _cite(evidence: dict) -> str:
    """Format an Evidence dict as a compact citation string.

    Returns ``"<source_path>@<commit>:<lines> (<commit_date>, confidence:
    <confidence>)"`` — the boundary claim's full provenance (source, commit,
    date, confidence). *lines* and *commit_date* are omitted when absent.
    """
    source = evidence.get("source_path", "")
    commit = evidence.get("commit", "")
    lines = evidence.get("lines", "")
    commit_date = evidence.get("commit_date", "")
    confidence = evidence.get("confidence", "")

    location = f"{source}@{commit}"
    if lines:
        location = f"{location}:{lines}"
    meta = (
        f"{commit_date}, confidence: {confidence}" if commit_date else f"confidence: {confidence}"
    )
    return f"{location} ({meta})"


def _section(title: str, level: int = 2) -> str:
    """Return a markdown heading line."""
    return f"{'#' * level} {title}\n"


# ---------------------------------------------------------------------------
# render_entity
# ---------------------------------------------------------------------------


def render_entity(store: EntityStore, entity: str) -> str:
    """Render a per-entity markdown boundary report.

    Reads the entity file on every call (no cache).  Raises :class:`KeyError`
    if *entity* is not in the store.

    Parameters
    ----------
    store:
        An :class:`~dominion_breaker.ledger.store.EntityStore` pointing at the
        project root.
    entity:
        The name of the entity to render (case-sensitive, must already exist).

    Returns
    -------
    str
        A markdown string containing:
        - A top-level heading with the entity name.
        - Owner line.
        - **Owned Concepts / Boundary Claims** section with each claim's text
          and its evidence citation (``source@commit:lines (confidence: …)``).
        - **Declared Flows (Dependencies)** section listing ``from → to [type]``
          for every flow entry in this entity's file.
        - **Extraction Recommendation** line derived from claim and flow count.

    Raises
    ------
    KeyError
        If *entity* does not exist in the store.
    """
    data = store.read_entity(entity)  # raises KeyError if absent

    lines: list[str] = []

    # -- Header ---------------------------------------------------------------
    lines.append(f"# Entity Report: {entity}\n")
    lines.append(f"**Owner:** {data.get('owner', 'unknown')}\n")
    lines.append("")

    # -- Boundary Claims section ----------------------------------------------
    lines.append(_section("Owned Concepts / Boundary Claims"))
    claims: list[dict] = data.get("claims", [])
    if claims:
        for claim in claims:
            text = claim.get("text", claim.get("type", "(no text)"))
            lines.append(f"- **{text}**")
            evidence = claim.get("evidence")
            if evidence and isinstance(evidence, dict):
                citation = _cite(evidence)
                lines.append(f"  - Citation: `{citation}`")
            lines.append("")
    else:
        lines.append("_(no claims recorded)_\n")

    # -- Flows section --------------------------------------------------------
    lines.append(_section("Declared Flows (Dependencies)"))
    flows: list[dict] = data.get("flows", [])
    if flows:
        for flow in flows:
            from_e = flow.get("from", "?")
            to_e = flow.get("to", "?")
            ftype = flow.get("type", "?")
            stance = flow.get("stance", "assert")
            lines.append(f"- `{from_e}` → `{to_e}` [{ftype}] (stance: {stance})")
        lines.append("")
    else:
        lines.append("_(no flows declared)_\n")

    # -- Extraction Recommendation --------------------------------------------
    lines.append(_section("Extraction Recommendation"))
    claim_count = len(claims)
    flow_count = len(flows)

    if claim_count == 0:
        recommendation = (
            f"Entity **{entity}** has no boundary claims yet. "
            "Record claims before scheduling extraction."
        )
    elif flow_count == 0:
        recommendation = (
            f"Recommend extracting **{entity}** as a standalone module: "
            f"{claim_count} boundary claim(s) defined, no outbound flows declared."
        )
    else:
        recommendation = (
            f"Recommend extracting **{entity}** after resolving {flow_count} declared flow(s): "
            f"{claim_count} boundary claim(s) defined. "
            "Verify flow reconciliation status in the roadmap before extraction."
        )
    lines.append(recommendation)
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# render_roadmap
# ---------------------------------------------------------------------------


def render_roadmap(store: EntityStore) -> str:
    """Render an aggregate decomposition roadmap across all entities.

    Reads every entity file and calls :func:`~dominion_breaker.ledger.flows.reconcile`
    on every call (no cache).

    Parameters
    ----------
    store:
        An :class:`~dominion_breaker.ledger.store.EntityStore` pointing at the
        project root.

    Returns
    -------
    str
        A markdown string containing:
        - A top-level heading.
        - **Candidate Entities** section listing every known entity and its
          owner + claim count.
        - **Flow Reconciliation Status** section, flows grouped under
          ``### Reconciled``, ``### Unreconciled``, and ``### Contested``
          sub-headings.
        - **Recommended Extraction Order** section: entities ordered by
          in-degree (fewest incoming flows first — extract leaves first).
          Ties broken alphabetically for determinism.
    """
    entity_names = store.list_entities()
    flow_results = reconcile(store)

    lines: list[str] = []

    # -- Header ---------------------------------------------------------------
    lines.append("# Decomposition Roadmap\n")

    # -- Candidate Entities ---------------------------------------------------
    lines.append(_section("Candidate Entities"))
    if entity_names:
        for name in entity_names:
            try:
                data = store.read_entity(name)
            except KeyError:
                continue
            owner = data.get("owner", "unknown")
            claim_count = len(data.get("claims", []))
            lines.append(f"- **{name}** (owner: `{owner}`, claims: {claim_count})")
        lines.append("")
    else:
        lines.append("_(no entities registered)_\n")

    # -- Flow Reconciliation Status -------------------------------------------
    lines.append(_section("Flow Reconciliation Status"))

    grouped: dict[FlowStatus, list] = {
        FlowStatus.RECONCILED: [],
        FlowStatus.UNRECONCILED: [],
        FlowStatus.CONTESTED: [],
    }
    for fr in flow_results:
        grouped[fr.status].append(fr)

    for status, label in (
        (FlowStatus.RECONCILED, "Reconciled"),
        (FlowStatus.UNRECONCILED, "Unreconciled"),
        (FlowStatus.CONTESTED, "Contested"),
    ):
        bucket = grouped[status]
        lines.append(_section(label, level=3))
        if bucket:
            for fr in bucket:
                lines.append(f"- `{fr.from_entity}` → `{fr.to_entity}` [{fr.flow_type}]")
            lines.append("")
        else:
            lines.append(f"_(no {label.lower()} flows)_\n")

    # -- Recommended Extraction Order -----------------------------------------
    lines.append(_section("Recommended Extraction Order"))
    lines.append(
        "_Entities with fewer incoming flows are extracted first (leaf-first ordering)._\n"
    )

    # Compute in-degree for each entity from reconciled + unreconciled flows
    # (contested flows are excluded from ordering as they need resolution first).
    in_degree: dict[str, int] = {name: 0 for name in entity_names}
    for fr in flow_results:
        if fr.status in (FlowStatus.RECONCILED, FlowStatus.UNRECONCILED):
            if fr.to_entity in in_degree:
                in_degree[fr.to_entity] += 1
            # Ensure the from side is also represented even if it has zero
            if fr.from_entity not in in_degree:
                in_degree[fr.from_entity] = 0

    ordered = sorted(entity_names, key=lambda n: (in_degree.get(n, 0), n))

    if ordered:
        for rank, name in enumerate(ordered, start=1):
            degree = in_degree.get(name, 0)
            lines.append(f"{rank}. **{name}** (in-degree: {degree})")
        lines.append("")
    else:
        lines.append("_(no entities to order)_\n")

    return "\n".join(lines)
