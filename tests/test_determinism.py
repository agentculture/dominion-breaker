"""Guardrail tests: the tool is a DETERMINISTIC ledger + verifier, NOT a reasoner.

These tests enforce the project's first load-bearing invariant (spec claims
c6/h11): no code path may invoke an LLM or the network, and every command's
output is a pure function of files + git, reproducible byte-for-byte across
runs.

Two distinct guardrails live here:

1. **No LLM / no network imports anywhere in the package.** We statically walk
   every ``*.py`` under ``dominion_breaker/`` with the stdlib :mod:`ast` module
   and assert NONE imports a module from the forbidden set (sockets, HTTP/URL
   clients, mail/ftp/telnet, and LLM SDKs). ``subprocess`` is explicitly
   *allowed* — it is the mechanism for read-only ``git`` invocations.

2. **Reproducibility.** We build a real fixture (a temp git repo with a
   ``.dominion/`` ledger populated through the real public APIs) and run read
   verbs (``reconcile``, ``render_roadmap``, and ``scan``'s discovery) TWICE,
   asserting the output is byte-identical across runs.

The static-import check is deliberately conservative: it inspects ``import X``
and ``from X import Y`` statements at every nesting level (module-level,
function-level, inside ``try`` blocks, etc.) via ``ast.walk``, so a lazily
imported ``requests`` would still be caught.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

from dominion_breaker.ledger.evidence import Evidence
from dominion_breaker.ledger.flows import assert_flow, reconcile
from dominion_breaker.ledger.store import EntityStore
from dominion_breaker.report.render import render_roadmap


# ---------------------------------------------------------------------------
# The forbidden set: LLM SDKs + anything that touches the network.
# ---------------------------------------------------------------------------
#
# Each entry is a top-level module name OR a dotted prefix. A module import is
# forbidden if its first dotted component (e.g. "urllib" in "urllib.request")
# is in this set, OR if the full dotted name is in this set. ``subprocess`` is
# intentionally NOT here — it is the sanctioned, read-only path to ``git``.

FORBIDDEN_MODULES: frozenset[str] = frozenset(
    {
        # --- raw sockets / low-level network ---
        "socket",
        # --- HTTP / URL clients (stdlib) ---
        "http",
        "http.client",
        "urllib",
        "urllib.request",
        "urllib.error",
        # --- other network protocols (stdlib) ---
        "ftplib",
        "telnetlib",
        "smtplib",
        # --- third-party HTTP clients ---
        "requests",
        "httpx",
        "aiohttp",
        "urllib3",
        # --- LLM / model SDKs ---
        "openai",
        "anthropic",
        "cohere",
        "transformers",
        "torch",
    }
)


# ---------------------------------------------------------------------------
# Locate the installed package on disk so we can walk its .py files.
# ---------------------------------------------------------------------------


def _package_root() -> Path:
    """Return the on-disk directory of the ``dominion_breaker`` package."""
    import dominion_breaker

    pkg_file = Path(dominion_breaker.__file__).resolve()
    return pkg_file.parent


def _iter_package_py_files() -> list[Path]:
    """Return every ``*.py`` file under the package, sorted for determinism."""
    root = _package_root()
    return sorted(root.rglob("*.py"))


def _imported_modules(tree: ast.AST) -> set[str]:
    """Return the set of fully-qualified module names imported anywhere in *tree*.

    Walks the entire AST (not just module-level) so that lazily-imported
    network/LLM modules buried inside functions or ``try`` blocks are still
    detected. For ``from X import Y`` we record the module ``X`` (relative
    imports, where ``node.module`` is ``None``, are skipped — they cannot name
    a forbidden top-level module).
    """
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            # ``node.level > 0`` means a relative import (``from . import x``);
            # ``node.module`` is then a package-internal name, never forbidden.
            if node.level == 0 and node.module:
                modules.add(node.module)
    return modules


def _is_forbidden(module_name: str) -> bool:
    """Return True if *module_name* names (or is under) a forbidden module."""
    if module_name in FORBIDDEN_MODULES:
        return True
    # Also catch submodules of a forbidden top-level package, e.g.
    # "urllib.parse" or "http.client" — the FIRST component being forbidden
    # means the whole import touches the network surface.
    top = module_name.split(".", 1)[0]
    return top in FORBIDDEN_MODULES


# ---------------------------------------------------------------------------
# Guardrail 1: no LLM / no network imports anywhere in the package.
# ---------------------------------------------------------------------------


class TestNoForbiddenImports:
    def test_package_has_python_files(self) -> None:
        """Sanity: the walk actually finds package source files to inspect."""
        py_files = _iter_package_py_files()
        assert py_files, (
            "no .py files found under the dominion_breaker package; the "
            "import-guardrail walk would be vacuously true otherwise"
        )

    def test_subprocess_is_allowed_not_forbidden(self) -> None:
        """``subprocess`` (used for read-only git) must NOT be in the deny set."""
        assert "subprocess" not in FORBIDDEN_MODULES

    def test_no_forbidden_module_imported_anywhere(self) -> None:
        """No package .py file may import an LLM or network module.

        On failure, the message names every offending (file, module) pair so the
        violation is actionable.
        """
        violations: list[str] = []
        for py_file in _iter_package_py_files():
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(py_file))
            for module_name in sorted(_imported_modules(tree)):
                if _is_forbidden(module_name):
                    violations.append(
                        f"{py_file}: forbidden import {module_name!r}"
                    )

        assert not violations, (
            "dominion_breaker must not import any LLM or network module "
            "(the tool is a deterministic ledger + verifier, not a reasoner). "
            "Offending imports:\n  " + "\n  ".join(violations)
        )

    @pytest.mark.parametrize(
        "module_name",
        sorted(FORBIDDEN_MODULES),
    )
    def test_each_forbidden_module_absent(self, module_name: str) -> None:
        """Per-module assertion so the failure pinpoints which one leaked.

        This complements the aggregate test above: if (say) ``requests`` ever
        creeps in, the parametrized case ``[requests]`` fails by name.
        """
        offenders: list[str] = []
        for py_file in _iter_package_py_files():
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for imported in _imported_modules(tree):
                if imported == module_name or imported.split(".", 1)[0] == module_name:
                    offenders.append(str(py_file))
        assert not offenders, (
            f"forbidden module {module_name!r} is imported by: "
            + ", ".join(sorted(set(offenders)))
        )


# ---------------------------------------------------------------------------
# Fixture: a real temp git repo with a populated .dominion/ ledger.
# ---------------------------------------------------------------------------


def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


@pytest.fixture()
def populated_repo(tmp_path: Path) -> Path:
    """A git repo whose ``.dominion/`` ledger is built via the real APIs.

    Creates two entities owned by two agents, adds cited claims (with
    repo-RELATIVE source paths), and asserts a corroborated flow + an
    unreconciled flow + a contested flow so the read verbs have non-trivial,
    varied state to render. Returns the repo root.
    """
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    _git(["config", "user.email", "test@example.com"], tmp_path)
    _git(["config", "user.name", "Test User"], tmp_path)

    # Some real source files so scan's discovery has something to find.
    (tmp_path / "models.py").write_text(
        "class User:\n    pass\n\n\nclass Account:\n    pass\n", encoding="utf-8"
    )
    (tmp_path / "services.py").write_text(
        "class PaymentService:\n    pass\n", encoding="utf-8"
    )
    pkg = tmp_path / "billing"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "invoice.py").write_text("class Invoice:\n    pass\n", encoding="utf-8")

    _git(["add", "-A"], tmp_path)
    _git(["commit", "-m", "initial commit"], tmp_path)

    head = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    store = EntityStore(tmp_path)
    store.create_entity("Payment", owner="agent-payment")
    store.create_entity("Invoice", owner="agent-invoice")

    # Cited claims — source paths are repo-RELATIVE.
    ev_payment = Evidence(
        source_path="services.py",
        commit=head,
        commit_date="2026-05-26",
        lines="1-2",
        confidence="high",
        reason="PaymentService owns payment logic",
    )
    ev_invoice = Evidence(
        source_path="billing/invoice.py",
        commit=head,
        commit_date="2026-05-26",
        lines="1-2",
        confidence="medium",
        reason="Invoice owns billing records",
    )
    store.add_claim(
        "Payment",
        {"text": "Payment owns charge processing", "evidence": ev_payment.to_dict()},
        owner="agent-payment",
    )
    store.add_claim(
        "Invoice",
        {"text": "Invoice owns billing records", "evidence": ev_invoice.to_dict()},
        owner="agent-invoice",
    )

    # A corroborated flow: Payment asserts dependency on Invoice; Invoice
    # corroborates → RECONCILED.
    assert_flow(store, "Payment", "Invoice", "dependency", owner="agent-payment")
    assert_flow(
        store,
        "Payment",
        "Invoice",
        "dependency",
        owner="agent-invoice",
        stance="corroborate",
    )
    # An unreconciled flow: only Payment mentions it.
    assert_flow(store, "Payment", "Invoice", "event-emit", owner="agent-payment")

    return tmp_path


# ---------------------------------------------------------------------------
# Guardrail 2: read verbs are pure functions of files + git (reproducible).
# ---------------------------------------------------------------------------


def _serialize_flow_results(results: list) -> str:
    """Deterministically serialize a list of FlowResult to a comparable string."""
    import json

    return json.dumps([r.to_dict() for r in results], sort_keys=True, indent=2)


class TestReproducibility:
    def test_reconcile_is_byte_identical_across_runs(self, populated_repo: Path) -> None:
        """Running reconcile twice on an unchanged ledger yields identical output."""
        store = EntityStore(populated_repo)
        first = _serialize_flow_results(reconcile(store))
        second = _serialize_flow_results(reconcile(store))
        assert first == second, "reconcile() output changed between identical runs"

    def test_reconcile_identical_with_fresh_store(self, populated_repo: Path) -> None:
        """A fresh EntityStore over the same files reconciles identically.

        Proves reconcile holds no hidden per-instance state — it is a pure
        function of the on-disk ledger.
        """
        first = _serialize_flow_results(reconcile(EntityStore(populated_repo)))
        second = _serialize_flow_results(reconcile(EntityStore(populated_repo)))
        assert first == second

    def test_render_roadmap_is_byte_identical_across_runs(
        self, populated_repo: Path
    ) -> None:
        """render_roadmap twice on an unchanged ledger is byte-for-byte identical."""
        store = EntityStore(populated_repo)
        first = render_roadmap(store)
        second = render_roadmap(store)
        assert first == second, "render_roadmap() output changed between identical runs"
        # And identical across a fresh store object too (no in-process cache).
        third = render_roadmap(EntityStore(populated_repo))
        assert first == third

    def test_scan_discovery_is_byte_identical_across_runs(
        self, populated_repo: Path
    ) -> None:
        """scan's candidate discovery is a pure function of the file tree."""
        import json

        from dominion_breaker.cli._commands.scan import _discover_candidates

        first = json.dumps(_discover_candidates(populated_repo), sort_keys=True, indent=2)
        second = json.dumps(
            _discover_candidates(populated_repo), sort_keys=True, indent=2
        )
        assert first == second, "scan discovery output changed between identical runs"

    def test_reconcile_reflects_state_not_run_count(self, populated_repo: Path) -> None:
        """reconcile output depends ONLY on ledger state, not how many times run.

        We run it three times interleaved with fresh stores; all three agree.
        """
        store = EntityStore(populated_repo)
        outputs = [
            _serialize_flow_results(reconcile(store)),
            _serialize_flow_results(reconcile(EntityStore(populated_repo))),
            _serialize_flow_results(reconcile(store)),
        ]
        assert outputs[0] == outputs[1] == outputs[2]
