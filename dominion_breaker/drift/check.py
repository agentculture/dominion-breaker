"""Pure-git drift classification for cited boundary claims.

A claim is cited at ``source_path@commit_a:lines`` (e.g. ``src.py@abc123:3-5``).
:func:`drift_check` re-reads that file at two commits via ``git show`` and
classifies what happened to the cited block by ``commit_b``:

  * ``UNCHANGED``           — the SAME line range at B equals the anchor text.
  * ``MOVED``               — anchor text not at those line numbers, but found
                              VERBATIM at exactly one OTHER position in B.
  * ``CHANGED``             — file exists at B but the anchor text is gone.
  * ``DELETED``             — the path is absent at B (``git show`` fails).
  * ``NEEDS_REVALIDATION``  — ambiguous: the anchor text matches more than once
                              at B, so the new position cannot be pinned down.

Design constraints (NON-NEGOTIABLE — mirrors the ledger layer):
- Zero third-party runtime deps; **stdlib only**.
- **No LLM calls, no network.** Classification is purely structural: it
  compares byte-for-byte text extracted from ``git show`` output. The only
  external process invoked is ``git`` itself, under ``cwd=repo_root``.
- Deterministic: the same repo + commits + line range always yields the same
  result.

The cited "anchor text" is the slice of the *commit_a* version of the file
covered by ``lines`` (a 1-indexed, inclusive ``"x-y"`` range, or ``""`` for a
whole-file claim). It is the ground truth we hunt for at ``commit_b``.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Optional

from dominion_breaker.ledger.evidence import Evidence

# Re-exported so callers can ``raise``/``except`` without importing
# subprocess directly. Kept thin: drift uses git as a read-only oracle.
__all__ = [
    "DriftStatus",
    "DriftResult",
    "drift_check",
    "drift_check_evidence",
    "DriftError",
]


# ---------------------------------------------------------------------------
# Error type
# ---------------------------------------------------------------------------


class DriftError(Exception):
    """Raised for malformed inputs (e.g. an unparsable ``lines`` range).

    Kept separate from :class:`dominion_breaker.cli._errors.CliError` so the
    drift layer has no dependency on CLI concerns; the CLI (task t11) should
    catch this and translate it at the boundary.
    """


# ---------------------------------------------------------------------------
# Status enum
# ---------------------------------------------------------------------------


class DriftStatus(str, Enum):
    """Classification of a cited claim's fate between two commits.

    Subclasses ``str`` so the value serialises cleanly to JSON (each member's
    value is its lower-cased, hyphenated label) while remaining a real enum
    for identity comparisons (``status is DriftStatus.MOVED``).
    """

    UNCHANGED = "unchanged"
    MOVED = "moved"
    CHANGED = "changed"
    DELETED = "deleted"
    NEEDS_REVALIDATION = "needs-revalidation"


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DriftResult:
    """Outcome of a single drift check.

    Parameters
    ----------
    status:
        The :class:`DriftStatus` classification.
    source_path:
        The path that was checked (echoed back for convenience).
    commit_a:
        The commit the claim was cited against.
    commit_b:
        The newer commit the claim was re-checked at.
    lines:
        The cited range (as supplied), e.g. ``"3-5"`` or ``""``.
    new_lines:
        Where the anchor text lives at ``commit_b``:
        * ``UNCHANGED`` — equal to ``lines`` (it did not move).
        * ``MOVED``     — the NEW range, e.g. ``"5-7"``.
        * otherwise (``CHANGED`` / ``DELETED`` / ``NEEDS_REVALIDATION``) —
          ``""`` (no single unambiguous new location).
    detail:
        Human-readable note (e.g. match count for ambiguity). May be empty.
    """

    status: DriftStatus
    source_path: str
    commit_a: str
    commit_b: str
    lines: str
    new_lines: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        """Return a flat, JSON-serializable ``dict[str, str]``."""
        return {
            "status": self.status.value,
            "source_path": self.source_path,
            "commit_a": self.commit_a,
            "commit_b": self.commit_b,
            "lines": self.lines,
            "new_lines": self.new_lines,
            "detail": self.detail,
        }


# ---------------------------------------------------------------------------
# Internal git + text helpers
# ---------------------------------------------------------------------------


def _git_show(repo_root: Path, commit: str, relpath: str) -> Optional[str]:
    """Return the text of ``<commit>:<relpath>`` via ``git show``.

    Returns ``None`` if the path does not exist at that commit (``git show``
    exits non-zero). Returns the file content (a possibly empty string) on
    success.

    Raises :class:`DriftError` only if ``git`` itself is missing from PATH —
    a true environment failure, distinct from "path absent at this commit".
    """
    spec = f"{commit}:{relpath}"
    try:
        result = subprocess.run(
            ["git", "show", spec],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:  # pragma: no cover - env-specific
        raise DriftError("git executable not found on PATH") from exc

    if result.returncode != 0:
        # A show failure has two very different causes: (a) the commit is fine
        # but this path isn't in it (a legitimate DELETED), or (b) the commit
        # itself doesn't resolve (a bad --to ref, etc.) — a real error that must
        # surface, not masquerade as drift. git's stderr conflates them, so we
        # disambiguate by asking whether the commit resolves at all.
        if _commit_resolves(repo_root, commit):
            return None  # commit is real, path simply absent there -> DELETED
        raise DriftError(
            f"cannot resolve commit {commit!r}: " f"{result.stderr.strip() or 'unknown git error'}"
        )
    return result.stdout


def _commit_resolves(repo_root: Path, commit: str) -> bool:
    """Return True if ``commit`` resolves to a real commit object in the repo."""
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def _split_lines(content: str) -> list[str]:
    """Split *content* into lines WITHOUT dropping a trailing newline's line.

    ``"a\\nb\\n".splitlines()`` gives ``["a", "b"]`` — correct here: each
    element is one logical source line, newline-stripped. We anchor on logical
    lines so that a missing/extra trailing newline does not, by itself, count
    as drift of an interior block.
    """
    return content.splitlines()


def _parse_range(lines: str) -> Optional[tuple[int, int]]:
    """Parse a 1-indexed inclusive ``"x-y"`` range into ``(start, end)``.

    Returns ``None`` for a whole-file claim (``lines == ""``). A bare single
    number ``"7"`` is treated as ``(7, 7)``.

    Raises :class:`DriftError` for anything unparsable (non-numeric, reversed,
    or zero/negative bounds).
    """
    s = lines.strip()
    if not s:
        return None
    try:
        if "-" in s:
            lo_str, hi_str = s.split("-", 1)
            lo, hi = int(lo_str), int(hi_str)
        else:
            lo = hi = int(s)
    except ValueError as exc:
        raise DriftError(f"Unparsable line range: {lines!r}") from exc
    if lo < 1 or hi < lo:
        raise DriftError(f"Invalid line range bounds: {lines!r}")
    return lo, hi


def _slice_block(content: str, span: Optional[tuple[int, int]]) -> list[str]:
    """Return the logical lines of *content* covered by *span* (1-indexed).

    ``span is None`` means the whole file. A span that runs past the end of
    the file is clamped to whatever lines exist (so an out-of-bounds cited
    range degrades to the available tail rather than raising).
    """
    file_lines = _split_lines(content)
    if span is None:
        return file_lines
    lo, hi = span
    # 1-indexed inclusive -> 0-indexed slice.
    return file_lines[lo - 1 : hi]


def _find_block_positions(haystack_lines: list[str], block: list[str]) -> list[int]:
    """Return every 1-indexed start line where *block* matches *haystack_lines*.

    A match is an exact, contiguous, in-order sequence of logical lines. An
    empty *block* never matches (returns ``[]``). Used to locate the anchor
    text at commit B.
    """
    if not block:
        return []
    n, m = len(haystack_lines), len(block)
    starts: list[int] = []
    for i in range(0, n - m + 1):
        if haystack_lines[i : i + m] == block:
            starts.append(i + 1)  # 1-indexed
    return starts


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def drift_check(
    repo_root: Path | str,
    source_path: str,
    commit_a: str,
    lines: str,
    commit_b: str,
) -> DriftResult:
    """Classify a cited claim's drift between *commit_a* and *commit_b*.

    Parameters
    ----------
    repo_root:
        Path to (any directory inside) the git repository. Passed as
        ``cwd`` to every ``git`` invocation.
    source_path:
        Repo-relative path to the cited source file (e.g. ``"src.py"``).
    commit_a:
        The commit the claim was cited against — defines the anchor text.
    lines:
        The cited 1-indexed inclusive range (``"3-5"``), a single line
        (``"7"``), or ``""`` for a whole-file claim.
    commit_b:
        The newer commit to re-check against.

    Returns
    -------
    DriftResult
        With a :class:`DriftStatus` and, for ``UNCHANGED`` / ``MOVED``, the
        line range where the anchor lives at ``commit_b``.

    Notes
    -----
    Purely structural and deterministic. The ONLY external process is ``git
    show`` (read-only). No LLM, no network. Classification compares
    byte-for-byte logical lines extracted from the two commits.
    """
    root = Path(repo_root)
    span = _parse_range(lines)  # may raise DriftError on malformed input

    # 1. Read the file at B (the new state). A bad --to ref is a user error
    #    and propagates as DriftError — never a silent DELETED.
    content_b = _git_show(root, commit_b, source_path)

    # Read the file at A (the citation's basis). If the *cited* commit itself
    # no longer resolves (e.g. history was rewritten/squashed), that is exactly
    # a revalidation case — the citation's anchor is gone — not a hard error.
    try:
        content_a = _git_show(root, commit_a, source_path)
    except DriftError:
        return DriftResult(
            status=DriftStatus.NEEDS_REVALIDATION,
            source_path=source_path,
            commit_a=commit_a,
            commit_b=commit_b,
            lines=lines,
            detail=f"cited commit {commit_a} no longer resolves",
        )

    # 2. DELETED: the path is gone at B.
    if content_b is None:
        return DriftResult(
            status=DriftStatus.DELETED,
            source_path=source_path,
            commit_a=commit_a,
            commit_b=commit_b,
            lines=lines,
            detail=f"{source_path} not present at {commit_b}",
        )

    # If the file did not exist at A either, there is no anchor to compare —
    # treat as needing revalidation (the citation itself is suspect).
    if content_a is None:
        return DriftResult(
            status=DriftStatus.NEEDS_REVALIDATION,
            source_path=source_path,
            commit_a=commit_a,
            commit_b=commit_b,
            lines=lines,
            detail=f"{source_path} not present at cited commit {commit_a}",
        )

    # 3. The anchor text = the cited slice of the A version.
    anchor_block = _slice_block(content_a, span)
    b_lines = _split_lines(content_b)

    # 4. UNCHANGED: the SAME range at B equals the anchor verbatim.
    same_range_block = _slice_block(content_b, span)
    if same_range_block == anchor_block:
        return DriftResult(
            status=DriftStatus.UNCHANGED,
            source_path=source_path,
            commit_a=commit_a,
            commit_b=commit_b,
            lines=lines,
            new_lines=lines,
        )

    # Whole-file claims cannot "move" — if the bytes differ, the file changed.
    if span is None:
        return DriftResult(
            status=DriftStatus.CHANGED,
            source_path=source_path,
            commit_a=commit_a,
            commit_b=commit_b,
            lines=lines,
            detail="whole-file content differs",
        )

    # 5. Search for the anchor text elsewhere in B.
    positions = _find_block_positions(b_lines, anchor_block)

    if len(positions) == 1:
        new_start = positions[0]
        new_end = new_start + len(anchor_block) - 1
        return DriftResult(
            status=DriftStatus.MOVED,
            source_path=source_path,
            commit_a=commit_a,
            commit_b=commit_b,
            lines=lines,
            new_lines=f"{new_start}-{new_end}",
        )

    if len(positions) > 1:
        # Ambiguous: the anchor appears verbatim at several places at B; we
        # cannot pin a single new location, so flag for human/agent review.
        return DriftResult(
            status=DriftStatus.NEEDS_REVALIDATION,
            source_path=source_path,
            commit_a=commit_a,
            commit_b=commit_b,
            lines=lines,
            detail=f"anchor text matches {len(positions)} locations at {commit_b}",
        )

    # 6. CHANGED: file exists at B but the anchor text is nowhere to be found.
    return DriftResult(
        status=DriftStatus.CHANGED,
        source_path=source_path,
        commit_a=commit_a,
        commit_b=commit_b,
        lines=lines,
        detail="anchor text not found at {commit_b}".format(commit_b=commit_b),
    )


def drift_check_evidence(
    repo_root: Path | str,
    evidence: Evidence,
    commit_b: str,
) -> DriftResult:
    """Convenience wrapper: classify drift for an :class:`Evidence` record.

    Pulls ``source_path``, ``commit`` (as commit A), and ``lines`` from
    *evidence* and re-checks them at *commit_b*. Equivalent to::

        drift_check(repo_root, evidence.source_path, evidence.commit,
                    evidence.lines, commit_b)
    """
    return drift_check(
        repo_root=repo_root,
        source_path=evidence.source_path,
        commit_a=evidence.commit,
        lines=evidence.lines,
        commit_b=commit_b,
    )
