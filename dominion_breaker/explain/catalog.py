"""Markdown catalog for ``dominion-breaker explain <path>``.

Each entry is verbatim markdown. Keys are command-path tuples. The empty tuple
and ``("dominion-breaker",)`` both resolve to the root entry.

Keep bodies self-contained: an agent reading one entry should get enough
context without chaining reads.
"""

from __future__ import annotations

_ROOT = """\
# dominion-breaker

A clonable template for AgentCulture mesh agents. It carries an agent-first CLI
(cited from the teken `python-cli` reference), a mesh identity (`culture.yaml` +
`CLAUDE.md`), the canonical guildmaster skill kit under `.claude/skills/`, and a
buildable/deployable package baseline. Clone it, rename the package, edit
`culture.yaml`, and you have a new agent.

## Verbs

- `dominion-breaker whoami` — identity probe from `culture.yaml`.
- `dominion-breaker learn` — structured self-teaching prompt.
- `dominion-breaker explain <path>` — markdown docs for any noun/verb.
- `dominion-breaker overview` — descriptive snapshot of the agent.
- `dominion-breaker doctor` — check the agent-identity invariants.
- `dominion-breaker cli overview` — describe the CLI surface.

## Exit-code policy

- `0` success
- `1` user-input error
- `2` environment / setup error
- `3+` reserved

## See also

- `dominion-breaker explain whoami`
- `dominion-breaker explain doctor`
"""

_WHOAMI = """\
# dominion-breaker whoami

Reports the agent's identity from `culture.yaml`: nick (`suffix`), backend,
served model, and the package version. Read-only.

## Usage

    dominion-breaker whoami
    dominion-breaker whoami --json
"""

_LEARN = """\
# dominion-breaker learn

Prints a structured self-teaching prompt covering purpose, command map,
exit-code policy, `--json` support, and the `explain` pointer.

## Usage

    dominion-breaker learn
    dominion-breaker learn --json
"""

_EXPLAIN = """\
# dominion-breaker explain <path>

Prints markdown documentation for any noun/verb path. Unlike `--help` (terse,
positional), `explain` is global and addressable by path.

## Usage

    dominion-breaker explain dominion-breaker
    dominion-breaker explain whoami
    dominion-breaker explain --json <path>
"""

_OVERVIEW = """\
# dominion-breaker overview

Read-only descriptive snapshot of the agent: identity (from `culture.yaml`), the
verb surface, and the sibling-pattern artifacts the template carries. Accepts an
ignored `target` so a stray path never hard-fails.

## Usage

    dominion-breaker overview
    dominion-breaker overview --json
"""

_DOCTOR = """\
# dominion-breaker doctor

Checks the agent-identity invariants `steward doctor` verifies:
prompt-file-present and backend-consistency (`claude` → `CLAUDE.md`), plus a
skills-present check. Exits 1 when unhealthy.

## Usage

    dominion-breaker doctor
    dominion-breaker doctor --json
"""

_CLI = """\
# dominion-breaker cli

Noun group for CLI-surface introspection. `cli overview` describes the CLI
itself (distinct from the global `overview`, which describes the agent).

## Usage

    dominion-breaker cli overview
    dominion-breaker cli overview --json
"""


ENTRIES: dict[tuple[str, ...], str] = {
    (): _ROOT,
    ("dominion-breaker",): _ROOT,
    ("whoami",): _WHOAMI,
    ("learn",): _LEARN,
    ("explain",): _EXPLAIN,
    ("overview",): _OVERVIEW,
    ("doctor",): _DOCTOR,
    ("cli",): _CLI,
    ("cli", "overview"): _CLI,
}
