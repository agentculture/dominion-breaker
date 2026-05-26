"""``dominion-breaker drift-check`` — verify cited claims against a new commit.

Re-verifies stored claims (in ``.dominion/entities/*.json``) against a newer
commit and reports which went stale. Uses the drift classification engine
(:mod:`dominion_breaker.drift.check`) to categorize each claim's status.

Exit code policy:
  * ``0`` — all claims are ``unchanged`` (or no claims exist).
  * Non-zero — at least one claim has a status other than ``unchanged``
    (e.g. ``moved``, ``changed``, ``deleted``, ``needs-revalidation``).

Output shape
------------
Text mode: one line per claim::

    unchanged example.py 2-3 abc123 def456
    moved other.py 5-6 abc123 def456 (new location: 7-9)
    changed third.py 1 abc123 def456 (anchor text not found at def456)

JSON mode: one JSON object per line, each with fields::

    {
      "status": "unchanged",
      "source_path": "example.py",
      "commit_a": "abc123",
      "commit_b": "def456",
      "lines": "2-3",
      "new_lines": "2-3",
      "detail": ""
    }
"""

from __future__ import annotations

import argparse
from pathlib import Path

from dominion_breaker.cli._errors import EXIT_USER_ERROR, CliError
from dominion_breaker.cli._output import emit_result
from dominion_breaker.drift.check import DriftError, drift_check
from dominion_breaker.ledger.store import EntityStore


def cmd_drift_check(args: argparse.Namespace) -> int:
    """Execute the drift-check command.

    Walks all entities in ``.dominion/entities/``, reads their claims, and
    re-checks each claim's evidence against the target commit (--to). Reports
    each result and returns an exit code reflecting overall staleness.

    Parameters
    ----------
    args:
        Parsed command-line arguments with fields:
        - ``from_commit``: optional override for commit_a (else use claim's commit)
        - ``to_commit``: required target commit
        - ``json``: whether to emit JSON

    Returns
    -------
    int
        ``0`` if all claims are unchanged, non-zero otherwise.

    Raises
    ------
    CliError
        On drift check failures, missing claims, or invalid commits.
    """
    json_mode = bool(getattr(args, "json", False))
    to_commit = args.to_commit
    from_commit_override = getattr(args, "from_commit", None)

    if not to_commit:
        raise CliError(
            code=EXIT_USER_ERROR,
            message="--to is required",
            remediation="provide the target commit with --to <commit>",
        )

    # The repo is the current working directory.
    repo_root = Path.cwd()

    # Load all stored claims from the ledger.
    store = EntityStore(repo_root)
    entities = store.list_entities()

    results = []
    has_stale_claim = False

    # Iterate through all entities and their claims.
    for entity_name in entities:
        try:
            entity_record = store.read_entity(entity_name)
        except KeyError:
            continue

        claims = entity_record.get("claims", [])

        for claim in claims:
            evidence = claim.get("evidence")
            if not evidence:
                continue

            source_path = evidence.get("source_path")
            commit_a = from_commit_override or evidence.get("commit")
            lines = evidence.get("lines", "")

            if not source_path or not commit_a:
                continue

            # Re-check the claim's drift.
            try:
                result = drift_check(
                    repo_root=repo_root,
                    source_path=source_path,
                    commit_a=commit_a,
                    lines=lines,
                    commit_b=to_commit,
                )
            except DriftError as err:
                raise CliError(
                    code=EXIT_USER_ERROR,
                    message=f"drift check failed for {source_path}: {err}",
                    remediation="check that source_path and line ranges are valid",
                ) from err

            results.append(result)

            # Track staleness: anything other than "unchanged" is stale.
            if result.status.value != "unchanged":
                has_stale_claim = True

    # Emit results.
    if json_mode:
        for result in results:
            emit_result(result.to_dict(), json_mode=True)
    else:
        for result in results:
            # Format: status source_path lines commit_a commit_b [detail]
            detail_str = f" ({result.detail})" if result.detail else ""
            line = (
                f"{result.status.value} {result.source_path} {result.lines} "
                f"{result.commit_a} {result.commit_b}{detail_str}"
            )
            emit_result(line, json_mode=False)

    # Return exit code based on staleness.
    return 1 if has_stale_claim else 0


def register(sub: argparse._SubParsersAction) -> None:
    """Register the drift-check command with the subparsers."""
    p = sub.add_parser(
        "drift-check",
        help="Re-verify stored claims against a newer commit and report staleness.",
    )
    p.add_argument(
        "--from",
        dest="from_commit",
        default=None,
        help="Override the commit_a for all claims (else use the claim's own commit).",
    )
    p.add_argument(
        "--to",
        dest="to_commit",
        required=True,
        help="Target commit to re-check claims against (required).",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON (one object per line).",
    )
    p.set_defaults(func=cmd_drift_check)
