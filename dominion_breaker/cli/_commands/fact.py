"""``dominion-breaker fact`` — assert a cited boundary claim for an entity.

Usage::

    dominion-breaker fact <Entity> \\
        --claim  <text> \\
        --source <path> \\
        [--lines  <a-b>] \\
        --confidence <high|medium|low> \\
        [--reason <text>] \\
        [--agent  <id>] \\
        [--json]

The verb writes a single cited boundary claim into the entity's per-entity
file (``.dominion/entities/<Entity>.json``).  The evidence record is stamped
with the repo's HEAD commit hash and date — the caller never supplies
commit/commit_date; they are always read from the repository snapshot.

This makes every claim auditable: you can always answer "which commit was the
codebase at when this claim was made?"

Error contract
--------------
Any missing or invalid provenance field is translated to a
:class:`~dominion_breaker.cli._errors.CliError` with
:attr:`~dominion_breaker.cli._errors.EXIT_USER_ERROR` (code 1).  The raw
:class:`~dominion_breaker.ledger.evidence.EvidenceError` never propagates to
the caller — no Python traceback is ever emitted.

Design notes
------------
- Operates on ``.dominion/`` rooted at the current working directory.
- The entity file is written atomically via
  :class:`~dominion_breaker.ledger.store.EntityStore` (temp-file + rename).
- ``--agent`` defaults to ``"dominion-breaker"``; pass an explicit owner when
  running multiple agents each owning a different entity.
- ``--json`` routes all output (result + errors) to the JSON format defined by
  :mod:`dominion_breaker.cli._output`.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from dominion_breaker.cli._errors import EXIT_USER_ERROR, CliError
from dominion_breaker.cli._output import emit_result
from dominion_breaker.ledger.evidence import CONFIDENCE_VALUES, Evidence, EvidenceError
from dominion_breaker.ledger.store import EntityStore
from dominion_breaker.repo.snapshot import snapshot

_DEFAULT_AGENT = "dominion-breaker"


# ---------------------------------------------------------------------------
# Handler
# ---------------------------------------------------------------------------


def cmd_fact(args: argparse.Namespace) -> None:
    """Handle the ``fact`` sub-command.

    Steps:
    1. Validate that required flags are present (–claim, --source,
       --confidence must all be supplied; confidence must be valid).
    2. Read the repo snapshot to get commit + commit_date.
    3. Build an Evidence record (catches EvidenceError → CliError).
    4. Store a claim dict via EntityStore.add_claim.
    5. Emit the result (text or JSON).
    """
    json_mode: bool = bool(getattr(args, "json", False))

    # -- 1. Validate user-supplied provenance --------------------------------

    claim_text: str = getattr(args, "claim", None) or ""
    if not claim_text or not claim_text.strip():
        raise CliError(
            code=EXIT_USER_ERROR,
            message="--claim is required and must be non-blank.",
            remediation=(
                "Provide the boundary claim text: "
                "fact <Entity> --claim 'Module X owns Y' ..."
            ),
        )

    source: str = getattr(args, "source", None) or ""
    if not source or not source.strip():
        raise CliError(
            code=EXIT_USER_ERROR,
            message="--source is required and must be a non-blank path.",
            remediation=(
                "Provide the path to the source file that supports this claim: "
                "--source path/to/module.py"
            ),
        )

    confidence: str = getattr(args, "confidence", None) or ""
    if not confidence or not confidence.strip():
        raise CliError(
            code=EXIT_USER_ERROR,
            message="--confidence is required.",
            remediation=(
                f"Provide a confidence level: --confidence <{'|'.join(sorted(CONFIDENCE_VALUES))}>"
            ),
        )
    if confidence not in CONFIDENCE_VALUES:
        raise CliError(
            code=EXIT_USER_ERROR,
            message=(
                f"Invalid --confidence value {confidence!r}. "
                f"Must be one of: {sorted(CONFIDENCE_VALUES)!r}."
            ),
            remediation=f"Use one of: {', '.join(sorted(CONFIDENCE_VALUES))}.",
        )

    lines: str = getattr(args, "lines", "") or ""
    reason: str = getattr(args, "reason", "") or ""
    entity: str = args.entity
    agent: str = getattr(args, "agent", None) or _DEFAULT_AGENT

    # -- 2. Snapshot: commit + commit_date come from the repo HEAD -----------

    snap = snapshot()  # CliError(EXIT_ENV_ERROR) if not in a git repo

    # -- 3. Build Evidence record --------------------------------------------

    try:
        evidence = Evidence(
            source_path=source,
            commit=snap.sha,
            commit_date=snap.commit_date,
            lines=lines,
            confidence=confidence,
            reason=reason,
        )
    except EvidenceError as exc:
        raise CliError(
            code=EXIT_USER_ERROR,
            message=f"Invalid evidence: {exc}",
            remediation=(
                "Ensure --source is non-blank and --confidence is one of "
                f"{sorted(CONFIDENCE_VALUES)!r}."
            ),
        ) from exc

    # -- 4. Store the claim --------------------------------------------------

    claim: dict = {
        "text": claim_text,
        "evidence": evidence.to_dict(),
    }

    store = EntityStore(root=Path.cwd())
    store.add_claim(entity=entity, claim=claim, owner=agent)

    # -- 5. Emit result ------------------------------------------------------

    result: dict = {
        "entity": entity,
        "owner": agent,
        "claim": claim,
    }
    if json_mode:
        emit_result(result, json_mode=True)
    else:
        ev = evidence
        lines_info = f" lines {ev.lines}" if ev.lines else ""
        emit_result(
            f"fact recorded: {entity} ← {claim_text!r}\n"
            f"  source:     {ev.source_path}{lines_info}\n"
            f"  commit:     {ev.commit}\n"
            f"  date:       {ev.commit_date}\n"
            f"  confidence: {ev.confidence}",
            json_mode=False,
        )


# ---------------------------------------------------------------------------
# Register with a subparsers action
# ---------------------------------------------------------------------------


def register(sub: argparse._SubParsersAction) -> None:
    """Register ``fact`` onto *sub* (a :class:`argparse._SubParsersAction`).

    Called by the top-level CLI assembler (``t14``) and by tests that build
    throwaway parsers.
    """
    p = sub.add_parser(
        "fact",
        help="Assert a cited boundary claim for an entity.",
        description=(
            "Write a single cited boundary claim into an entity's ledger file.\n"
            "The commit hash and date are taken from the repo HEAD — not user-supplied."
        ),
    )
    p.add_argument(
        "entity",
        metavar="ENTITY",
        help="Name of the domain entity this claim belongs to.",
    )
    p.add_argument(
        "--claim",
        metavar="TEXT",
        help="The boundary claim to record.",
        default=None,
    )
    p.add_argument(
        "--source",
        metavar="PATH",
        help="Repo-relative or absolute path to the source file supporting this claim.",
        default=None,
    )
    p.add_argument(
        "--lines",
        metavar="A-B",
        help="Line range in SOURCE that supports the claim, e.g. '120-188'. Optional.",
        default="",
    )
    p.add_argument(
        "--confidence",
        metavar="LEVEL",
        help=f"Confidence level: one of {', '.join(sorted(CONFIDENCE_VALUES))}.",
        default=None,
    )
    p.add_argument(
        "--reason",
        metavar="TEXT",
        help="Human-readable rationale for this claim. Optional.",
        default="",
    )
    p.add_argument(
        "--agent",
        metavar="ID",
        help=(
            f"Agent identity / entity owner (default: {_DEFAULT_AGENT!r}). "
            "Each entity must have a single consistent owner."
        ),
        default=_DEFAULT_AGENT,
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON output.",
    )
    p.set_defaults(func=cmd_fact)
