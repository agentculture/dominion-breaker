"""``dominion-breaker claim`` / ``release`` / ``entities`` — entity lease management.

These verbs acquire and free leases on domain entities, ensuring single ownership
and preventing concurrent modification. Leases are stored in ``.dominion/leases/``
and entities are persisted in ``.dominion/entities/`` under the current working
directory.

The CLI maps :class:`LeaseError` and :class:`OwnershipError` to structured
:class:`CliError` exceptions so agents can parse failures programmatically.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from dominion_breaker.cli._errors import EXIT_USER_ERROR, CliError
from dominion_breaker.cli._output import emit_result
from dominion_breaker.ledger.lease import LeaseError, LeaseManager
from dominion_breaker.ledger.store import OwnershipError, EntityStore

_DEFAULT_AGENT = "dominion-breaker"


def cmd_claim(args: argparse.Namespace) -> None:
    """Acquire a lease on an entity and create it in the store.

    Raises
    ------
    CliError
        When the entity is already claimed by a different agent (lease conflict).
    """
    entity = args.entity
    agent = args.agent
    root = Path.cwd()

    lease_mgr = LeaseManager(root)
    store = EntityStore(root)

    try:
        lease_mgr.claim(entity, agent)
        store.create_entity(entity, agent)
    except LeaseError as err:
        raise CliError(
            code=EXIT_USER_ERROR,
            message=str(err),
            remediation=f"try a different entity name or wait for the lease to expire",
        ) from err
    except OwnershipError as err:
        raise CliError(
            code=EXIT_USER_ERROR,
            message=str(err),
            remediation=f"you do not own this entity; contact the current owner",
        ) from err

    # Read back the entity to emit it
    entity_data = store.read_entity(entity)

    json_mode = bool(getattr(args, "json", False))
    if json_mode:
        emit_result(entity_data, json_mode=True)
        return

    # Text output
    msg = f"claimed entity: {entity} (owner: {agent})"
    emit_result(msg, json_mode=False)


def cmd_release(args: argparse.Namespace) -> None:
    """Release the lease on an entity.

    Raises
    ------
    CliError
        When the entity is held by a different agent.
    """
    entity = args.entity
    agent = args.agent
    root = Path.cwd()

    lease_mgr = LeaseManager(root)

    try:
        lease_mgr.release(entity, agent)
    except LeaseError as err:
        raise CliError(
            code=EXIT_USER_ERROR,
            message=str(err),
            remediation=f"you do not own this entity; contact the current owner",
        ) from err

    json_mode = bool(getattr(args, "json", False))
    if json_mode:
        result = {"entity": entity, "released": True}
        emit_result(result, json_mode=True)
        return

    # Text output
    msg = f"released entity: {entity}"
    emit_result(msg, json_mode=False)


def cmd_entities(args: argparse.Namespace) -> None:
    """List all entities present in the store (optionally filtered by owner).

    Note: The current implementation lists all entities. A future enhancement
    could filter by ``--agent`` to list only entities owned by the agent.
    """
    root = Path.cwd()
    store = EntityStore(root)

    entities = store.list_entities()

    json_mode = bool(getattr(args, "json", False))
    if json_mode:
        emit_result(entities, json_mode=True)
        return

    # Text output: one per line
    if entities:
        msg = "\n".join(entities)
    else:
        msg = "(no entities)"
    emit_result(msg, json_mode=False)


def register(sub: argparse._SubParsersAction) -> None:
    """Register the entity/claim verb group under the top-level subparsers.

    Three verbs are registered:
    - ``claim <Entity>`` — acquire a lease and create an entity file
    - ``release <Entity>`` — free the lease
    - ``entities`` — list all entities
    """

    # --- claim ---------------------------------------------------------------
    claim_parser = sub.add_parser(
        "claim",
        help="Acquire a lease on an entity and register it in the store.",
    )
    claim_parser.add_argument("entity", help="Name of the entity to claim.")
    claim_parser.add_argument(
        "--agent",
        default=_DEFAULT_AGENT,
        help=f"Agent identifier (default: {_DEFAULT_AGENT}).",
    )
    claim_parser.add_argument("--json", action="store_true", help="Emit structured JSON.")
    claim_parser.set_defaults(func=cmd_claim)

    # --- release ---------------------------------------------------------------
    release_parser = sub.add_parser(
        "release",
        help="Release the lease on an entity.",
    )
    release_parser.add_argument("entity", help="Name of the entity to release.")
    release_parser.add_argument(
        "--agent",
        default=_DEFAULT_AGENT,
        help=f"Agent identifier (default: {_DEFAULT_AGENT}).",
    )
    release_parser.add_argument("--json", action="store_true", help="Emit structured JSON.")
    release_parser.set_defaults(func=cmd_release)

    # --- entities ---------------------------------------------------------------
    entities_parser = sub.add_parser(
        "entities",
        help="List all entities in the store.",
    )
    entities_parser.add_argument(
        "--agent",
        help="(future) Filter to entities owned by this agent.",
    )
    entities_parser.add_argument("--json", action="store_true", help="Emit structured JSON.")
    entities_parser.set_defaults(func=cmd_entities)
