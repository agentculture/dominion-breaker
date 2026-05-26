"""Git repository snapshot — pure subprocess, zero third-party deps.

Captures the HEAD sha, commit date (ISO-8601), current branch, and repo root
of the git repository that contains *path* (defaulting to cwd). Writes the
result to ``<root>/.dominion/snapshot.json`` and returns a frozen
:class:`RepoSnapshot` dataclass.

Raises :class:`dominion_breaker.cli._errors.CliError` with
``EXIT_ENV_ERROR`` (2) if *path* is not inside a git repository.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dominion_breaker.cli._errors import EXIT_ENV_ERROR, CliError


# ---------------------------------------------------------------------------
# Public dataclass
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RepoSnapshot:
    """Immutable snapshot of a git repository's current state."""

    sha: str
    commit_date: str
    branch: str
    root: str

    def to_dict(self) -> dict[str, str]:
        """Return a plain :class:`dict` with the four snapshot fields."""
        return {
            "sha": self.sha,
            "commit_date": self.commit_date,
            "branch": self.branch,
            "root": self.root,
        }


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _git(args: list[str], cwd: Path) -> str:
    """Run a git command under *cwd* and return stripped stdout.

    Raises :class:`CliError` (code 2) if the command fails (e.g. *cwd* is not
    inside a git repo).
    """
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        raise CliError(
            code=EXIT_ENV_ERROR,
            message="git executable not found on PATH",
            remediation="Install git and ensure it is available on your PATH.",
        )
    if result.returncode != 0:
        raise CliError(
            code=EXIT_ENV_ERROR,
            message=f"Not a git repository (or git command failed): {cwd}",
            remediation=(
                "Run dominion-breaker from inside a git repository, "
                "or pass the path to a git repository with --path."
            ),
        )
    return result.stdout.strip()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def snapshot(path: Optional[Path] = None) -> RepoSnapshot:
    """Capture a snapshot of the git repo that contains *path*.

    Parameters
    ----------
    path:
        Directory inside the target git repository.  Defaults to
        :func:`pathlib.Path.cwd`.

    Returns
    -------
    RepoSnapshot
        Frozen dataclass with ``sha``, ``commit_date``, ``branch``, and
        ``root`` fields.  Also writes ``<root>/.dominion/snapshot.json``.

    Raises
    ------
    CliError
        With ``code=EXIT_ENV_ERROR`` (2) when *path* is not inside a git repo.
    """
    cwd = Path(path) if path is not None else Path.cwd()
    cwd = cwd.resolve()

    sha = _git(["rev-parse", "HEAD"], cwd)
    commit_date = _git(["show", "-s", "--format=%cI", "HEAD"], cwd)
    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], cwd)
    root_str = _git(["rev-parse", "--show-toplevel"], cwd)
    root = Path(root_str).resolve()

    snap = RepoSnapshot(
        sha=sha,
        commit_date=commit_date,
        branch=branch,
        root=str(root),
    )

    # Write .dominion/snapshot.json
    dominion_dir = root / ".dominion"
    dominion_dir.mkdir(parents=True, exist_ok=True)
    json_path = dominion_dir / "snapshot.json"
    json_path.write_text(
        json.dumps(snap.to_dict(), indent=2),
        encoding="utf-8",
    )

    return snap
