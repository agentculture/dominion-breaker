# Build Plan — dominion-breaker breaks a monolith with a fleet of entity agents: each agent claims one domain entity, interrogates the code, and writes cited boundary facts and cross-entity flows into one shared ledger — the single source of truth for the decomposition — which stays verifiable as the code changes

slug: `dominion-breaker-breaks-a-monolith-with-a-fleet-of` · status: `exported` · from frame: `dominion-breaker-breaks-a-monolith-with-a-fleet-of`

> dominion-breaker breaks a monolith with a fleet of entity agents: each agent claims one domain entity, interrogates the code, and writes cited boundary facts and cross-entity flows into one shared ledger — the single source of truth for the decomposition — which stays verifiable as the code changes

## Tasks

### t1 — Repo snapshot module (dominion_breaker/repo/snapshot.py)

- acceptance:
  - snapshot() in a git repo returns HEAD sha, ISO commit date, branch and repo root and writes .dominion/snapshot.json; in a non-git dir it raises CliError with exit code 2

### t2 — Evidence model + provenance validation (dominion_breaker/ledger/evidence.py)

- covers: c5, h10, c9
- acceptance:
  - Evidence(path, commit, commit_date, lines, confidence, reason) serializes to a cite/agenda-compatible dict and round-trips; a record missing source, commit, commit_date or confidence raises EvidenceError (the tool rejects it)

### t3 — Per-entity ledger store (dominion_breaker/ledger/store.py)

- covers: c8, h1
- acceptance:
  - EntityStore reads/writes .dominion/entities/<Entity>.json with a single owning agent; a stress test forking N workers each writing M claims to DISTINCT entities yields exactly N*M claims, every file valid JSON, with no lost or torn writes

### t4 — Per-entity O_EXCL lease (dominion_breaker/ledger/lease.py)

- covers: c11, h4
- acceptance:
  - claim(entity, agent) creates an O_EXCL lease file and succeeds once; a second claim by a different agent is rejected, never silently granted a duplicate; release() and TTL-expiry free the lease

### t5 — Flow model + read-time reconciliation (dominion_breaker/ledger/flows.py)

- depends on: t2, t3
- covers: c10, h3
- acceptance:
  - a flow asserted in Payment's file with no corroboration in Invoice's file is reported UNRECONCILED naming both endpoints; both-assert => reconciled; one-denies => contested; reconciliation reads across entity files and writes no shared file

### t6 — Pure-git drift-check (dominion_breaker/drift/check.py)

- depends on: t1, t2
- covers: c9, h2, c4, h9
- acceptance:
  - drift_check(claim, commitB) classifies a span cited at path@commitA:Lx-y as unchanged/moved/changed/deleted using ONLY git (no LLM); a fixture repo with known edits validates each classification, giving a machine-checkable staleness verdict

### t7 — Per-entity report + aggregate decomposition view (dominion_breaker/report/render.py)

- depends on: t2, t3, t5
- covers: c3, h8
- acceptance:
  - render_entity(<Entity>) emits a markdown report (owned concepts, deps, flows, boundary claims with citations, recommendation); render_roadmap() aggregates all entity files into one coherent decomposition view; re-running after a commit annotates which claims went stale

### t8 — entity/claim CLI verbs (dominion_breaker/cli/_commands/entity.py)

- depends on: t3, t4
- acceptance:
  - 'claim <Entity>' acquires a lease and creates the entity file; 'release <Entity>' frees it; 'entities' lists owned entities; a double-claim surfaces the lease rejection through the CLI error contract; --json supported

### t9 — fact/assert CLI verb (dominion_breaker/cli/_commands/fact.py)

- depends on: t1, t2, t3
- acceptance:
  - 'fact <Entity> --claim <text> --source <path> --lines a-b --confidence <lvl> --reason <text>' writes a cited boundary claim (commit+date from snapshot) into the entity file; omitting any provenance field is rejected via the CLI error contract; --json supported

### t10 — flow + reconcile CLI verbs (dominion_breaker/cli/_commands/flow.py)

- depends on: t5
- acceptance:
  - 'flow <From> --to <To> --type <dependency|foreign-write|event-emit|event-consume|command> ...' records a flow assertion in the asserting entity's file; 'reconcile' prints reconciled/unreconciled/contested flows naming both endpoints; --json supported

### t11 — drift-check CLI verb (dominion_breaker/cli/_commands/drift_check.py)

- depends on: t6
- acceptance:
  - 'drift-check --from <sha> --to <ref>' prints each stored claim's status (unchanged/moved/changed/deleted/needs-revalidation); exit code reflects whether any claim went stale; --json supported

### t12 — scan CLI verb (dominion_breaker/cli/_commands/scan.py)

- depends on: t1
- acceptance:
  - 'scan .' writes .dominion/snapshot.json and lists candidate entities (top-level modules, model/entity names, routes, services) each with an initial confidence score; --json supported

### t13 — report + roadmap + entity status CLI verbs (dominion_breaker/cli/_commands/report.py)

- depends on: t7
- acceptance:
  - 'report <Entity>' prints the per-entity report; 'roadmap' prints the aggregate decomposition view; 'status <Entity>' prints unresolved items (pending reconciliations, missing evidence) for that entity; all support --json

### t14 — Register noun groups + agent-drivable smoke test (dominion_breaker/cli/__init__.py + tests/test_cli_loop.py)

- depends on: t8, t9, t10, t11, t12, t13
- covers: c2, h7
- acceptance:
  - every new verb is registered in _build_parser() and reachable; an integration test drives claim->fact->flow->reconcile using ONLY documented CLI verbs (no LLM) and asserts the ledger plus a human-readable report are produced

### t15 — Determinism + topology-agnostic guardrail tests (tests/test_determinism.py, tests/test_topology_agnostic.py)

- depends on: t2, t3, t4, t5, t6, t7
- covers: c6, h11, c19, h6
- acceptance:
  - a test asserts no dominion_breaker module imports an LLM/network client and that command output is a pure function of files+git (byte-identical across repeated runs); a second asserts the ledger schema has no absolute repo path and identical shape whether written by one orchestrator+subagents or independent sessions

### t16 — End-to-end fleet integration test (tests/test_e2e_fleet.py)

- depends on: t14, t11, t10
- covers: c1, h5, c7, h12
- acceptance:
  - two agents each claim a distinct entity and write cited claims+flows; 'reconcile' surfaces a deliberately-induced cross-entity conflict naming both entities; after a synthetic commit 'drift-check' flips at least one claim's status — all assertions made against CLI output
