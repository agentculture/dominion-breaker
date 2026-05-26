"""``dominion-breaker report``, ``roadmap``, and ``status`` — decomposition views.

Three command verbs surface the ledger to humans/agents:

1. **``report <Entity>``** — Per-entity boundary report (claims, flows, extraction recommendation).
   Reads the entity file and calls :func:`~dominion_breaker.report.render.render_entity`
   to produce markdown. Raises :class:`~dominion_breaker.cli._errors.CliError` with
   ``EXIT_USER_ERROR`` if the entity does not exist.

2. **``roadmap``** — Aggregate decomposition roadmap (candidate entities, flow reconciliation
   status, recommended extraction order). Calls
   :func:`~dominion_breaker.report.render.render_roadmap` to produce markdown.

3. **``status <Entity>``** — Unresolved items for an entity: unreconciled or contested flows
   involving it, and claims missing evidence. Reads entity file and calls
   :func:`~dominion_breaker.ledger.flows.reconcile` to filter pending flows.
   Raises :class:`~dominion_breaker.cli._errors.CliError` with ``EXIT_USER_ERROR`` if
   the entity does not exist.

All three support ``--json`` to emit structured output: ``{"entity": "…", "markdown": "…"}``
for per-entity commands, and ``{"markdown": "…"}`` for roadmap.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from dominion_breaker.cli._errors import EXIT_USER_ERROR, CliError
from dominion_breaker.cli._output import emit_result
from dominion_breaker.ledger.flows import FlowStatus, reconcile
from dominion_breaker.ledger.store import EntityStore
from dominion_breaker.report.render import render_entity, render_roadmap


def cmd_report(args: argparse.Namespace) -> None:
    """Handler for ``report <Entity>``."""
    entity = args.entity
    json_mode = bool(getattr(args, "json", False))

    try:
        store = EntityStore(Path.cwd())
        markdown = render_entity(store, entity)
    except KeyError:
        raise CliError(
            EXIT_USER_ERROR,
            f"entity {entity!r} not found in .dominion/entities/",
            remediation=(
                f"Use 'dominion-breaker scan' to discover entities, then "
                f"'dominion-breaker claim {entity}' to register it."
            ),
        )

    if json_mode:
        payload = {
            "entity": entity,
            "markdown": markdown,
        }
        emit_result(payload, json_mode=True)
    else:
        emit_result(markdown, json_mode=False)


def cmd_roadmap(args: argparse.Namespace) -> None:
    """Handler for ``roadmap``."""
    json_mode = bool(getattr(args, "json", False))

    store = EntityStore(Path.cwd())
    markdown = render_roadmap(store)

    if json_mode:
        payload = {
            "markdown": markdown,
        }
        emit_result(payload, json_mode=True)
    else:
        emit_result(markdown, json_mode=False)


def cmd_status(args: argparse.Namespace) -> None:
    """Handler for ``status <Entity>``."""
    entity = args.entity
    json_mode = bool(getattr(args, "json", False))

    store = EntityStore(Path.cwd())

    # Verify entity exists
    try:
        entity_data = store.read_entity(entity)
    except KeyError:
        raise CliError(
            EXIT_USER_ERROR,
            f"entity {entity!r} not found in .dominion/entities/",
            remediation=(
                f"Use 'dominion-breaker scan' to discover entities, then "
                f"'dominion-breaker claim {entity}' to register it."
            ),
        )

    # Get all flow reconciliation results
    flow_results = reconcile(store)

    # Filter to flows involving this entity where status is not RECONCILED
    unresolved_flows = [
        fr
        for fr in flow_results
        if (fr.from_entity == entity or fr.to_entity == entity)
        and fr.status != FlowStatus.RECONCILED
    ]

    # Check for claims missing evidence
    claims = entity_data.get("claims", [])
    claims_missing_evidence = [
        claim
        for claim in claims
        if not claim.get("evidence") or not isinstance(claim.get("evidence"), dict)
    ]

    # Format output
    if json_mode:
        payload = {
            "entity": entity,
            "unresolved_flows": [
                {
                    "status": fr.status.value,
                    "from_entity": fr.from_entity,
                    "to_entity": fr.to_entity,
                    "flow_type": fr.flow_type,
                }
                for fr in unresolved_flows
            ],
            "claims_missing_evidence": [
                {
                    "text": claim.get("text", claim.get("type", "(no text)")),
                    "type": claim.get("type", "unknown"),
                }
                for claim in claims_missing_evidence
            ],
        }
        emit_result(payload, json_mode=True)
    else:
        # Text mode: render a readable status report
        lines = []
        lines.append(f"# Status: {entity}\n")

        if unresolved_flows:
            lines.append("## Unresolved Flows\n")
            for fr in unresolved_flows:
                status_label = fr.status.value.upper()
                lines.append(
                    f"- [{status_label}] `{fr.from_entity}` → `{fr.to_entity}` [{fr.flow_type}]"
                )
            lines.append("")
        else:
            lines.append("## Unresolved Flows\n")
            lines.append("_(all flows reconciled)_\n")

        if claims_missing_evidence:
            lines.append("## Claims Missing Evidence\n")
            for claim in claims_missing_evidence:
                text = claim.get("text", claim.get("type", "(no text)"))
                lines.append(f"- **{text}**")
            lines.append("")
        else:
            lines.append("## Claims Missing Evidence\n")
            lines.append("_(all claims have evidence)_\n")

        markdown = "\n".join(lines)
        emit_result(markdown, json_mode=False)


def register(sub: argparse._SubParsersAction) -> None:
    """Register report, roadmap, and status subcommands."""
    # -- report <Entity> --
    p_report = sub.add_parser(
        "report",
        help="Render per-entity boundary report with claims, flows, and extraction recommendation.",
    )
    p_report.add_argument("entity", help="Name of the entity to report on.")
    p_report.add_argument("--json", action="store_true", help="Emit structured JSON.")
    p_report.set_defaults(func=cmd_report)

    # -- roadmap --
    p_roadmap = sub.add_parser(
        "roadmap",
        help="Aggregate decomposition roadmap: entities, flow status, extraction order.",
    )
    p_roadmap.add_argument("--json", action="store_true", help="Emit structured JSON.")
    p_roadmap.set_defaults(func=cmd_roadmap)

    # -- status <Entity> --
    p_status = sub.add_parser(
        "status",
        help="Show unresolved items for an entity: pending flows and claims lacking evidence.",
    )
    p_status.add_argument("entity", help="Name of the entity to check status for.")
    p_status.add_argument("--json", action="store_true", help="Emit structured JSON.")
    p_status.set_defaults(func=cmd_status)
