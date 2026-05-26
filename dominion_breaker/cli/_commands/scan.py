"""``dominion-breaker scan`` — snapshot a repo and list candidate domain entities.

Captures a git repository snapshot via :func:`dominion_breaker.repo.snapshot.snapshot`
and performs a deterministic, pure-heuristic pass over the file tree to discover
candidate domain entities.  No LLM, no network calls.

Candidate discovery rules (v0)
-------------------------------
Sources are examined in the following order; each candidate is deduplicated by
name (first occurrence wins) before the final list is sorted by name.

1. **Top-level packages** — directories that contain an ``__init__.py`` file.
   *kind* = ``package``.  Base confidence = ``medium``.

2. **Top-level modules** — top-level ``*.py`` files (excluding ``__init__.py``).
   *kind* = ``module``.  Base confidence = ``low``.

3. **Class definitions** — all ``class`` statements found by the :mod:`ast`
   module inside any top-level ``*.py`` file (including files inside packages
   at their own top level).  *kind* = ``class``.  Base confidence = ``low``.

Test code is excluded by default: test directories (``tests/`` / ``test/``)
and test files (``test_*.py`` / ``*_test.py`` / ``conftest.py``) are skipped at
the source level, so their classes never become candidates. Pass
``--include-tests`` to consider them anyway.

Confidence adjustments (applied after the class kind is set)
-------------------------------------------------------------
* Source file is ``models.py`` / inside a ``models/`` directory →
  class gets ``high`` confidence.
* Source file is ``services.py`` / inside a ``services/`` directory →
  class gets ``high`` confidence.
* Source file is ``routes.py``, ``controllers.py``, ``views.py``, or
  inside a ``routes/`` / ``controllers/`` directory →
  class gets ``high`` confidence.
* Package or module whose stem matches those same hint names →
  confidence bumped to ``high``.

Output shape
------------
Text mode: one line per candidate: ``<name>  <kind>  <confidence>  <source>``.

JSON mode::

    {
      "snapshot": { ... RepoSnapshot fields ... },
      "candidates": [
        {
          "name": "User",
          "kind": "class",
          "confidence": "high",
          "source": "models.py"
        },
        ...
      ]
    }

Candidates are sorted alphabetically by *name* so output is deterministic.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
from pathlib import Path

from dominion_breaker.cli._errors import EXIT_USER_ERROR, CliError
from dominion_breaker.cli._output import emit_result
from dominion_breaker.repo.snapshot import snapshot as _snapshot

# ---------------------------------------------------------------------------
# Constants — hint names that bump confidence to "high"
# ---------------------------------------------------------------------------

_HIGH_CONFIDENCE_STEMS: frozenset[str] = frozenset(
    {
        "models",
        "model",
        "services",
        "service",
        "routes",
        "route",
        "controllers",
        "controller",
        "views",
        "view",
        "entities",
        "entity",
        "repositories",
        "repository",
        "domain",
    }
)

# ---------------------------------------------------------------------------
# Constants — test artifacts excluded from candidate discovery by default
# ---------------------------------------------------------------------------

# Directory names that mark test code (matched against any path component).
_TEST_DIR_NAMES: frozenset[str] = frozenset({"tests", "test"})

# Filename globs that mark test code. Matched case-sensitively (see
# ``_is_test_path``) so discovery stays byte-identical across platforms.
_TEST_FILE_GLOBS: tuple[str, ...] = ("test_*.py", "*_test.py", "conftest.py")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _stem_is_high_hint(stem: str) -> bool:
    """Return True when *stem* is a domain-hint name that boosts confidence."""
    return stem.lower() in _HIGH_CONFIDENCE_STEMS


def _file_is_high_hint(path: Path) -> bool:
    """Return True when *path* (relative to repo root) deserves high confidence."""
    # Any component of the path (stem of a .py file, or a directory name)
    # matches the hint set.
    for part in path.parts:
        stem = Path(part).stem if part.endswith(".py") else part
        if _stem_is_high_hint(stem):
            return True
    return False


def _is_test_path(rel_path: Path) -> bool:
    """Return True when *rel_path* (relative to repo root) is a test artifact.

    A path is a test artifact when any directory component is a test directory
    name (``tests`` / ``test``) or the final filename matches a test file glob
    (``test_*.py`` / ``*_test.py`` / ``conftest.py``). Globs are matched with
    :func:`fnmatch.fnmatchcase` (case-sensitive) so discovery is deterministic
    across platforms — Python's own test discovery is lowercase-``test_`` by
    convention, so this loses nothing in practice.
    """
    if any(part in _TEST_DIR_NAMES for part in rel_path.parts):
        return True
    return any(fnmatch.fnmatchcase(rel_path.name, glob) for glob in _TEST_FILE_GLOBS)


def _extract_classes(py_file: Path) -> list[str]:
    """Return the names of all top-level class definitions in *py_file*.

    Returns an empty list if the file cannot be parsed (syntax errors, I/O
    errors) — scan must not fail because of a single bad source file.
    """
    try:
        source = py_file.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source, filename=str(py_file))
    except (OSError, SyntaxError):
        return []
    return [node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)]


def _discover_candidates(root: Path, include_tests: bool = False) -> list[dict[str, str]]:
    """Return a sorted, deduplicated list of candidate entity records.

    The algorithm is purely heuristic and deterministic — same tree → same
    output regardless of filesystem ordering.

    Parameters
    ----------
    root:
        Absolute path to the git repo root that should be scanned.
    include_tests:
        When ``False`` (the default), test directories and test files (see
        :func:`_is_test_path`) are skipped — test code is never a domain
        entity. When ``True``, every source file is considered, restoring the
        pre-0.3 behavior.
    """
    seen: dict[str, dict[str, str]] = {}  # name → record (first wins)

    def _add(name: str, kind: str, confidence: str, source: str) -> None:
        if name not in seen:
            seen[name] = {
                "name": name,
                "kind": kind,
                "confidence": confidence,
                "source": source,
            }

    # Collect top-level entries — sort for determinism
    top_entries = sorted(root.iterdir(), key=lambda p: p.name)

    py_files_to_scan: list[Path] = []  # relative to root

    for entry in top_entries:
        # Skip hidden / dot directories (e.g. .git, .dominion)
        if entry.name.startswith("."):
            continue

        if entry.is_dir():
            # Skip test directories (tests/, test/) unless explicitly included.
            if not include_tests and _is_test_path(entry.relative_to(root)):
                continue
            init_py = entry / "__init__.py"
            if init_py.is_file():
                # Top-level package
                confidence = "high" if _stem_is_high_hint(entry.name) else "medium"
                _add(entry.name, "package", confidence, entry.name + "/")
                # Scan all .py files in this package (one level deep for v0)
                for py in sorted(entry.glob("*.py"), key=lambda p: p.name):
                    rel = py.relative_to(root)
                    # Skip test files (test_*.py, conftest.py, …) inside an
                    # otherwise-normal package unless explicitly included.
                    if not include_tests and _is_test_path(rel):
                        continue
                    py_files_to_scan.append(rel)

        elif entry.is_file() and entry.suffix == ".py" and entry.name != "__init__.py":
            # Skip top-level test modules (test_*.py, conftest.py, …).
            if not include_tests and _is_test_path(entry.relative_to(root)):
                continue
            # Top-level module
            stem = entry.stem
            confidence = "high" if _stem_is_high_hint(stem) else "low"
            _add(stem, "module", confidence, entry.name)
            rel = entry.relative_to(root)
            py_files_to_scan.append(rel)

    # Extract class definitions from all collected .py files
    for rel_path in sorted(py_files_to_scan, key=str):
        # Defense-in-depth: the collection points above already exclude test
        # files, but re-check so the "no test classes by default" invariant
        # holds regardless of how a path entered py_files_to_scan.
        if not include_tests and _is_test_path(rel_path):
            continue
        abs_path = root / rel_path
        confidence = "high" if _file_is_high_hint(rel_path) else "low"
        for cls_name in _extract_classes(abs_path):
            _add(cls_name, "class", confidence, str(rel_path))

    # Sort by name for determinism
    return sorted(seen.values(), key=lambda r: r["name"])


# ---------------------------------------------------------------------------
# Command handler
# ---------------------------------------------------------------------------


def cmd_scan(args: argparse.Namespace) -> int:
    """Handler for ``dominion-breaker scan <path>``."""
    json_mode = bool(getattr(args, "json", False))
    include_tests = bool(getattr(args, "include_tests", False))
    raw_path: str = args.path

    # Validate path
    target = Path(raw_path).expanduser().resolve()
    if not target.exists():
        raise CliError(
            code=EXIT_USER_ERROR,
            message=f"Path does not exist: {raw_path}",
            remediation="Pass an existing directory that is inside a git repository.",
        )
    if not target.is_dir():
        raise CliError(
            code=EXIT_USER_ERROR,
            message=f"Path is not a directory: {raw_path}",
            remediation="Pass a directory path, not a file.",
        )

    # Capture snapshot — raises CliError(EXIT_ENV_ERROR) if not a git repo
    snap = _snapshot(target)

    # Discover candidates
    candidates = _discover_candidates(Path(snap.root), include_tests=include_tests)

    # Persist the discovery to a machine-readable ledger artifact so agents can
    # pick entities to claim without re-running the scan (and so a later run can
    # diff against it).
    entities_json = Path(snap.root) / ".dominion" / "entities.json"
    entities_json.parent.mkdir(parents=True, exist_ok=True)
    entities_json.write_text(
        json.dumps(
            {"snapshot": snap.to_dict(), "candidates": candidates},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    if json_mode:
        payload = {
            "snapshot": snap.to_dict(),
            "candidates": candidates,
        }
        emit_result(payload, json_mode=True)
    else:
        # Text output: summary header + one line per candidate
        lines = [f"snapshot: {snap.sha[:12]}  branch: {snap.branch}  root: {snap.root}"]
        lines.append(f"candidates: {len(candidates)}")
        lines.append("")
        for c in candidates:
            lines.append(f"  {c['name']:<40} {c['kind']:<10} {c['confidence']:<8} {c['source']}")
        emit_result("\n".join(lines), json_mode=False)

    return 0


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def register(sub: argparse._SubParsersAction) -> None:
    """Register the ``scan`` verb under the given subparsers action."""
    p = sub.add_parser(
        "scan",
        help="Snapshot the repo and list candidate domain entities.",
        description=(
            "Captures a git repository snapshot and performs a deterministic "
            "heuristic pass over the file tree to discover candidate domain "
            "entities (packages, modules, classes). "
            "Confidence scores reflect how strongly a name or location hints "
            "at domain significance. "
            "Test files and directories (tests/, test/, test_*.py, *_test.py, "
            "conftest.py) are excluded by default; pass --include-tests to "
            "include them."
        ),
    )
    p.add_argument(
        "path",
        metavar="PATH",
        help="Path to (or inside) the git repository to scan. Defaults to '.'.",
        nargs="?",
        default=".",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON output.",
    )
    p.add_argument(
        "--include-tests",
        action="store_true",
        help=(
            "Include test files and directories (tests/, test/, test_*.py, "
            "*_test.py, conftest.py) in candidate discovery. Excluded by default."
        ),
    )
    p.set_defaults(func=cmd_scan)
