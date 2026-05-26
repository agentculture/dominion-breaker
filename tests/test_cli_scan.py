"""Tests for dominion_breaker.cli._commands.scan — TDD for task t12.

Test approach: build a throwaway argparse parser, call register(sub),
parse ["scan", str(tmp_path)], invoke args.func(args).  A tiny fixture tree
is created under tmp_path with a git repo, a package with __init__.py,
models.py (two classes), services.py (one class).

Acceptance criteria encoded:
- scan <path> writes .dominion/snapshot.json via snapshot()
- candidate list includes top-level modules/packages, class names, route/service hints
- --json supported; output is deterministic for a fixed input tree
- non-existent path raises CliError(EXIT_USER_ERROR)
"""

from __future__ import annotations

import argparse
import io
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from dominion_breaker.cli._errors import EXIT_USER_ERROR, CliError

# ---------------------------------------------------------------------------
# Helpers: build a throwaway parser
# ---------------------------------------------------------------------------


def _make_parser() -> tuple[argparse.ArgumentParser, argparse._SubParsersAction]:
    """Return a fresh (parser, subparsers) pair for isolated registration."""
    from dominion_breaker.cli._commands import scan  # noqa: PLC0415 — intentional late import

    parser = argparse.ArgumentParser(prog="test-scan")
    sub = parser.add_subparsers(dest="command")
    scan.register(sub)
    return parser, sub


def _parse_and_run(args: list[str]) -> tuple[argparse.Namespace, int | None]:
    """Parse *args* and invoke args.func; return (namespace, return_code)."""
    parser, _ = _make_parser()
    ns = parser.parse_args(args)
    rc = ns.func(ns)
    return ns, rc


# ---------------------------------------------------------------------------
# Fixture: tiny git repo with a package + models + services
# ---------------------------------------------------------------------------


@pytest.fixture()
def fixture_repo(tmp_path: Path) -> Path:
    """A minimal git repo with a package, models.py, and services.py."""
    # Init git repo
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.email", "test@example.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.name", "Test User"],
        check=True,
        capture_output=True,
    )

    # Top-level package: myapp/
    pkg = tmp_path / "myapp"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("# myapp package\n", encoding="utf-8")

    # Top-level module: standalone.py
    (tmp_path / "standalone.py").write_text("# standalone module\n", encoding="utf-8")

    # models.py defines two classes
    (tmp_path / "models.py").write_text(
        "class User:\n    pass\n\nclass Product:\n    pass\n",
        encoding="utf-8",
    )

    # services.py defines one class (service hint)
    (tmp_path / "services.py").write_text(
        "class OrderService:\n    pass\n",
        encoding="utf-8",
    )

    # routes.py with one class (route hint)
    (tmp_path / "routes.py").write_text(
        "class UserRouter:\n    pass\n",
        encoding="utf-8",
    )

    # Commit everything
    subprocess.run(
        ["git", "-C", str(tmp_path), "add", "."],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "commit", "-m", "initial"],
        check=True,
        capture_output=True,
    )
    return tmp_path


@pytest.fixture()
def fixture_repo_with_tests(tmp_path: Path) -> Path:
    """A git repo mixing real domain code with test artifacts.

    Real domain code that MUST be discovered:
      - ``models.py`` → ``Widget``
      - ``myapp/`` package (with ``service.py`` → ``WidgetService``)
    Test artifacts that MUST be excluded by default:
      - ``tests/`` package with ``test_foo.py`` (``TestThing`` + ``FakeThing``)
      - root ``conftest.py`` (``ConftestHelper``)
      - root ``something_test.py`` (``SomethingTest``)
      - ``myapp/test_helpers.py`` (``HelperTest``) — a test file living inside
        an otherwise-normal package
    """
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.email", "test@example.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.name", "Test User"],
        check=True,
        capture_output=True,
    )

    # Real domain code
    (tmp_path / "models.py").write_text("class Widget:\n    pass\n", encoding="utf-8")
    pkg = tmp_path / "myapp"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("# myapp package\n", encoding="utf-8")
    (pkg / "service.py").write_text("class WidgetService:\n    pass\n", encoding="utf-8")
    # A test file inside the otherwise-normal package
    (pkg / "test_helpers.py").write_text("class HelperTest:\n    pass\n", encoding="utf-8")

    # Test artifacts
    tdir = tmp_path / "tests"
    tdir.mkdir()
    (tdir / "__init__.py").write_text("", encoding="utf-8")
    (tdir / "test_foo.py").write_text(
        "class TestThing:\n    pass\n\n\nclass FakeThing:\n    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "conftest.py").write_text("class ConftestHelper:\n    pass\n", encoding="utf-8")
    (tmp_path / "something_test.py").write_text(
        "class SomethingTest:\n    pass\n", encoding="utf-8"
    )

    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "commit", "-m", "initial"],
        check=True,
        capture_output=True,
    )
    return tmp_path


# ---------------------------------------------------------------------------
# T12-AC1: scan <path> writes .dominion/snapshot.json
# ---------------------------------------------------------------------------


def test_scan_writes_snapshot_json(fixture_repo: Path) -> None:
    """`scan <path>` writes .dominion/snapshot.json via snapshot()."""
    _parse_and_run(["scan", str(fixture_repo)])
    json_path = fixture_repo / ".dominion" / "snapshot.json"
    assert json_path.exists(), ".dominion/snapshot.json not found"
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert "sha" in data
    assert "branch" in data


def test_scan_returns_zero(fixture_repo: Path) -> None:
    """`scan <path>` returns exit code 0 on success."""
    _, rc = _parse_and_run(["scan", str(fixture_repo)])
    assert rc == 0


# ---------------------------------------------------------------------------
# T12-AC2: candidate list
# ---------------------------------------------------------------------------


def _collect_candidates(
    fixture_repo: Path, extra_args: list[str] | None = None
) -> list[dict[str, Any]]:
    """Run scan --json and return the 'candidates' list.

    Uses capsys-style stdout capture via a StringIO redirect so the
    already-bound ``emit_result`` reference in scan.py still works.
    """
    import sys  # noqa: PLC0415

    from dominion_breaker.cli._commands import scan  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog="test-scan")
    sub = parser.add_subparsers(dest="command")
    scan.register(sub)

    args = ["scan", str(fixture_repo), "--json"] + (extra_args or [])
    ns = parser.parse_args(args)

    buf = io.StringIO()
    orig_stdout = sys.stdout
    sys.stdout = buf
    try:
        ns.func(ns)
    finally:
        sys.stdout = orig_stdout

    output = buf.getvalue().strip()
    assert output, "scan emitted no output"
    payload = json.loads(output)
    return payload["candidates"]


def test_scan_lists_top_level_package(fixture_repo: Path) -> None:
    """Top-level package myapp/ appears as a candidate."""
    candidates = _collect_candidates(fixture_repo)
    names = [c["name"] for c in candidates]
    assert "myapp" in names, f"'myapp' not in candidates: {names}"


def test_scan_lists_top_level_module(fixture_repo: Path) -> None:
    """Top-level standalone.py module appears as a candidate."""
    candidates = _collect_candidates(fixture_repo)
    names = [c["name"] for c in candidates]
    assert "standalone" in names, f"'standalone' not in candidates: {names}"


def test_scan_lists_class_from_models(fixture_repo: Path) -> None:
    """Classes defined in models.py (User, Product) appear as candidates."""
    candidates = _collect_candidates(fixture_repo)
    names = [c["name"] for c in candidates]
    assert "User" in names, f"'User' not in candidates: {names}"
    assert "Product" in names, f"'Product' not in candidates: {names}"


def test_scan_lists_service_class(fixture_repo: Path) -> None:
    """Service class OrderService from services.py appears as a candidate."""
    candidates = _collect_candidates(fixture_repo)
    names = [c["name"] for c in candidates]
    assert "OrderService" in names, f"'OrderService' not in candidates: {names}"


def test_scan_lists_route_class(fixture_repo: Path) -> None:
    """Route class UserRouter from routes.py appears as a candidate."""
    candidates = _collect_candidates(fixture_repo)
    names = [c["name"] for c in candidates]
    assert "UserRouter" in names, f"'UserRouter' not in candidates: {names}"


def test_candidate_record_has_required_fields(fixture_repo: Path) -> None:
    """Every candidate record has name, kind, confidence, and source fields."""
    candidates = _collect_candidates(fixture_repo)
    assert candidates, "empty candidate list"
    for c in candidates:
        assert "name" in c, f"missing 'name' in {c}"
        assert "kind" in c, f"missing 'kind' in {c}"
        assert "confidence" in c, f"missing 'confidence' in {c}"
        assert "source" in c, f"missing 'source' in {c}"


def test_candidate_confidence_is_valid(fixture_repo: Path) -> None:
    """Every candidate has a confidence value of 'high', 'medium', or 'low'."""
    candidates = _collect_candidates(fixture_repo)
    valid = {"high", "medium", "low"}
    for c in candidates:
        assert c["confidence"] in valid, f"unexpected confidence {c['confidence']!r}"


def test_service_class_has_high_confidence(fixture_repo: Path) -> None:
    """OrderService (in services.py) gets 'high' confidence due to service hint."""
    candidates = _collect_candidates(fixture_repo)
    svc = next((c for c in candidates if c["name"] == "OrderService"), None)
    assert svc is not None
    assert svc["confidence"] == "high", f"expected high, got {svc['confidence']}"


def test_model_class_has_high_confidence(fixture_repo: Path) -> None:
    """User (in models.py) gets 'high' confidence due to model hint."""
    candidates = _collect_candidates(fixture_repo)
    user = next((c for c in candidates if c["name"] == "User"), None)
    assert user is not None
    assert user["confidence"] == "high", f"expected high, got {user['confidence']}"


def test_route_class_has_high_confidence(fixture_repo: Path) -> None:
    """UserRouter (in routes.py) gets 'high' confidence due to route hint."""
    candidates = _collect_candidates(fixture_repo)
    router = next((c for c in candidates if c["name"] == "UserRouter"), None)
    assert router is not None
    assert router["confidence"] == "high", f"expected high, got {router['confidence']}"


# ---------------------------------------------------------------------------
# T12-AC3: --json flag and determinism
# ---------------------------------------------------------------------------


def test_scan_json_flag_produces_valid_json(
    fixture_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`scan --json` emits valid JSON to stdout."""
    from dominion_breaker.cli._commands import scan  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog="test-scan")
    sub = parser.add_subparsers(dest="command")
    scan.register(sub)
    ns = parser.parse_args(["scan", str(fixture_repo), "--json"])
    ns.func(ns)
    out = capsys.readouterr().out.strip()
    payload = json.loads(out)
    assert "candidates" in payload
    assert isinstance(payload["candidates"], list)


def test_scan_text_output_contains_candidate_names(
    fixture_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`scan` text output includes candidate names."""
    _parse_and_run(["scan", str(fixture_repo)])
    out = capsys.readouterr().out
    assert "User" in out or "myapp" in out, f"expected candidate names in: {out}"


def test_scan_is_deterministic(fixture_repo: Path) -> None:
    """Two runs on the same tree produce identical candidate lists."""
    candidates1 = _collect_candidates(fixture_repo)
    candidates2 = _collect_candidates(fixture_repo)
    assert candidates1 == candidates2, "scan is non-deterministic"


def test_scan_candidates_sorted_by_name(fixture_repo: Path) -> None:
    """Candidate list is sorted alphabetically by name for determinism."""
    candidates = _collect_candidates(fixture_repo)
    names = [c["name"] for c in candidates]
    assert names == sorted(names), f"candidates not sorted: {names}"


# ---------------------------------------------------------------------------
# T12-AC4: error on non-existent path
# ---------------------------------------------------------------------------


def test_scan_nonexistent_path_raises_cli_error(tmp_path: Path) -> None:
    """`scan <nonexistent>` raises CliError with EXIT_USER_ERROR."""
    from dominion_breaker.cli._commands import scan  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog="test-scan")
    sub = parser.add_subparsers(dest="command")
    scan.register(sub)
    ns = parser.parse_args(["scan", str(tmp_path / "does_not_exist")])
    with pytest.raises(CliError) as exc_info:
        ns.func(ns)
    assert exc_info.value.code == EXIT_USER_ERROR


def test_scan_non_git_path_raises_cli_error(tmp_path: Path) -> None:
    """`scan <non-git dir>` raises CliError (git required for snapshot)."""
    from dominion_breaker.cli._commands import scan  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog="test-scan")
    sub = parser.add_subparsers(dest="command")
    scan.register(sub)
    ns = parser.parse_args(["scan", str(tmp_path)])
    with pytest.raises(CliError):
        ns.func(ns)


# ---------------------------------------------------------------------------
# T12-AC5: JSON output schema
# ---------------------------------------------------------------------------


def test_scan_json_output_has_snapshot_field(
    fixture_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`scan --json` output includes a 'snapshot' field."""
    from dominion_breaker.cli._commands import scan  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog="test-scan")
    sub = parser.add_subparsers(dest="command")
    scan.register(sub)
    ns = parser.parse_args(["scan", str(fixture_repo), "--json"])
    ns.func(ns)
    payload = json.loads(capsys.readouterr().out)
    assert "snapshot" in payload


def test_scan_json_snapshot_has_sha(fixture_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """`scan --json` snapshot sub-object has sha and branch."""
    from dominion_breaker.cli._commands import scan  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog="test-scan")
    sub = parser.add_subparsers(dest="command")
    scan.register(sub)
    ns = parser.parse_args(["scan", str(fixture_repo), "--json"])
    ns.func(ns)
    payload = json.loads(capsys.readouterr().out)
    assert "sha" in payload["snapshot"]
    assert "branch" in payload["snapshot"]


# ---------------------------------------------------------------------------
# Test-artifact exclusion (default-on) + --include-tests opt-out
# ---------------------------------------------------------------------------

_TEST_ARTIFACT_NAMES = [
    "TestThing",
    "FakeThing",
    "ConftestHelper",
    "SomethingTest",
    "HelperTest",
    "tests",
]


def test_scan_excludes_tests_by_default(fixture_repo_with_tests: Path) -> None:
    """By default, test classes, test files, and the tests/ package are absent."""
    names = [c["name"] for c in _collect_candidates(fixture_repo_with_tests)]
    for artifact in _TEST_ARTIFACT_NAMES:
        assert artifact not in names, f"{artifact!r} should be excluded, got: {names}"


def test_scan_includes_real_class_by_default(fixture_repo_with_tests: Path) -> None:
    """Exclusion is surgical: real domain code is still discovered."""
    names = [c["name"] for c in _collect_candidates(fixture_repo_with_tests)]
    assert "Widget" in names, f"'Widget' missing: {names}"
    assert "models" in names, f"'models' missing: {names}"
    assert "WidgetService" in names, f"'WidgetService' missing: {names}"
    assert "myapp" in names, f"'myapp' missing: {names}"


def test_scan_include_tests_flag_includes_test_artifacts(
    fixture_repo_with_tests: Path,
) -> None:
    """--include-tests restores the full candidate set (real + test artifacts)."""
    names = [c["name"] for c in _collect_candidates(fixture_repo_with_tests, ["--include-tests"])]
    for artifact in _TEST_ARTIFACT_NAMES:
        assert artifact in names, f"{artifact!r} should be included, got: {names}"
    assert "Widget" in names, f"'Widget' missing with --include-tests: {names}"


def test_scan_exclusion_is_deterministic(fixture_repo_with_tests: Path) -> None:
    """Repeated default scans of the same tree produce identical candidate lists."""
    first = _collect_candidates(fixture_repo_with_tests)
    second = _collect_candidates(fixture_repo_with_tests)
    assert first == second, "test-aware scan is non-deterministic"


def test_is_test_path_predicate() -> None:
    """_is_test_path matches test dirs/files and leaves substring-traps alone."""
    from dominion_breaker.cli._commands.scan import _is_test_path  # noqa: PLC0415

    # Test artifacts → True
    assert _is_test_path(Path("tests/test_x.py"))
    assert _is_test_path(Path("test/foo.py"))
    assert _is_test_path(Path("conftest.py"))
    assert _is_test_path(Path("a/b_test.py"))
    assert _is_test_path(Path("pkg/test_helpers.py"))
    # Real code (incl. substring traps) → False
    assert not _is_test_path(Path("models.py"))
    assert not _is_test_path(Path("myapp/__init__.py"))
    assert not _is_test_path(Path("contest.py"))  # not conftest
    assert not _is_test_path(Path("latest.py"))  # contains "test" but no match
    assert not _is_test_path(Path("testing/x.py"))  # dir "testing" != "test"
