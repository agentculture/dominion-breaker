"""``dominion-breaker flow`` and ``dominion-breaker reconcile`` CLI verbs.

``flow`` records a single flow assertion in the asserting entity's file.
``reconcile`` reads all entity files and reports reconciliation status.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from dominion_breaker.cli._errors import CliError, EXIT_USER_ERROR
from dominion_breaker.cli._output import emit_result
from dominion_breaker.ledger.flows import FLOW_TYPES, STANCES, assert_flow, reconcile
from dominion_breaker.ledger.store import EntityStore


def cmd_flow(args: argparse.Namespace) -> None:
    """Handle the ``flow`` command.

    Records a single flow assertion into the entity file owned by ``--agent``.
    """
    from_entity = args.from_entity
    to_entity = args.to
    flow_type = args.type
    stance = getattr(args, "stance", "assert")
    agent = getattr(args, "agent", None)
    json_mode = bool(getattr(args, "json", False))

    # Validate flow type
    if flow_type not in FLOW_TYPES:
        raise CliError(
            EXIT_USER_ERROR,
            f"invalid flow type {flow_type!r}; must be one of: {', '.join(sorted(FLOW_TYPES))}",
            f"Use one of: {', '.join(sorted(FLOW_TYPES))}",
        )

    # Validate stance
    if stance not in STANCES:
        raise CliError(
            EXIT_USER_ERROR,
            f"invalid stance {stance!r}; must be one of: {', '.join(sorted(STANCES))}",
            f"Use one of: {', '.join(sorted(STANCES))}",
        )

    # Determine owner (sensible default: none given → use from_entity-based name)
    owner = agent if agent else f"agent-{from_entity.lower()}"

    # Get the store at cwd/.dominion
    cwd = Path.cwd()
    store = EntityStore(cwd)

    # Record the flow
    try:
        assert_flow(
            store,
            from_entity,
            to_entity,
            flow_type,
            owner,
            stance=stance,
            evidence=None,
        )
    except ValueError as e:
        # Shouldn't happen due to validation above, but handle defensively
        raise CliError(
            EXIT_USER_ERROR,
            str(e),
            "Check flow type and stance values.",
        ) from e

    # Emit result
    result = {
        "status": "ok",
        "from": from_entity,
        "to": to_entity,
        "type": flow_type,
        "stance": stance,
        "owner": owner,
    }

    if json_mode:
        emit_result(result, json_mode=True)
    else:
        text = (
            f"recorded flow: {from_entity} --[{flow_type}]--> {to_entity}\n"
            f"  stance: {stance}\n"
            f"  owner: {owner}"
        )
        emit_result(text, json_mode=False)


def cmd_reconcile(args: argparse.Namespace) -> None:
    """Handle the ``reconcile`` command.

    Reads all entity files and prints reconciliation status for each flow.
    """
    json_mode = bool(getattr(args, "json", False))

    # Get the store at cwd/.dominion
    cwd = Path.cwd()
    store = EntityStore(cwd)

    # Run reconciliation
    results = reconcile(store)

    if json_mode:
        # Output as JSON array of FlowResult.to_dict()
        data = [r.to_dict() for r in results]
        emit_result(data, json_mode=True)
    else:
        # Output human-readable text
        if not results:
            emit_result("no flows to reconcile", json_mode=False)
            return

        lines = []
        # Group by status for readability
        reconciled = [r for r in results if r.status.value == "reconciled"]
        unreconciled = [r for r in results if r.status.value == "unreconciled"]
        contested = [r for r in results if r.status.value == "contested"]

        if reconciled:
            lines.append(f"RECONCILED ({len(reconciled)}):")
            for r in reconciled:
                lines.append(
                    f"  {r.from_entity} --[{r.flow_type}]--> {r.to_entity}"
                )

        if unreconciled:
            lines.append(f"UNRECONCILED ({len(unreconciled)}):")
            for r in unreconciled:
                lines.append(
                    f"  {r.from_entity} --[{r.flow_type}]--> {r.to_entity}"
                )

        if contested:
            lines.append(f"CONTESTED ({len(contested)}):")
            for r in contested:
                lines.append(
                    f"  {r.from_entity} --[{r.flow_type}]--> {r.to_entity}"
                )

        emit_result("\n".join(lines), json_mode=False)


def register(sub: argparse._SubParsersAction) -> None:
    """Register ``flow`` and ``reconcile`` subcommands."""
    # flow command
    p_flow = sub.add_parser(
        "flow",
        help="Record a flow assertion between two entities.",
    )
    p_flow.add_argument(
        "from_entity",
        help="Source entity of the flow.",
    )
    p_flow.add_argument(
        "--to",
        required=True,
        dest="to",
        help="Target entity of the flow.",
    )
    p_flow.add_argument(
        "--type",
        required=True,
        dest="type",
        help="Flow type: dependency, foreign-write, event-emit, event-consume, or command.",
    )
    p_flow.add_argument(
        "--stance",
        default="assert",
        choices=list(STANCES),
        help="Assertion stance: assert, corroborate, or deny (default: assert).",
    )
    p_flow.add_argument(
        "--agent",
        help="Agent ID asserting this flow (default: agent-<from_entity>).",
    )
    p_flow.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON.",
    )
    p_flow.set_defaults(func=cmd_flow)

    # reconcile command
    p_reconcile = sub.add_parser(
        "reconcile",
        help="Reconcile all flows across entities.",
    )
    p_reconcile.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON.",
    )
    p_reconcile.set_defaults(func=cmd_reconcile)
