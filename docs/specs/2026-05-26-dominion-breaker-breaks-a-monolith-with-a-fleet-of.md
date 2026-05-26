# dominion-breaker breaks a monolith with a fleet of entity agents: each agent claims one domain entity, interrogates the code, and writes cited boundary facts and cross-entity flows into one shared ledger — the single source of truth for the decomposition — which stays verifiable as the code changes

> dominion-breaker breaks a monolith with a fleet of entity agents: each agent claims one domain entity, interrogates the code, and writes cited boundary facts and cross-entity flows into one shared ledger — the single source of truth for the decomposition — which stays verifiable as the code changes

## Audience

- AI agents (mesh peers or orchestrated subagents) decomposing a monolith together, plus the human architect who reviews and arbitrates the result

## Before → After

- Before: today monolith decomposition is one big un-evidenced LLM opinion: no shared state between agents, no provenance, and it rots silently the moment code changes
- After: instead of one agent emitting a single split opinion, many entity agents collaboratively build an auditable, cited decomposition in a shared ledger that survives code drift

## Why it matters

- architectural conclusions must be auditable and re-verifiable — no boundary claim without source, commit, date, and confidence; stale claims must be detectable after new commits

## Requirements

- Concurrency-safe ledger: multiple agents writing claims/flows for different entities never corrupt or lose each other's writes (append-only or per-entity partitioned)
  - honesty: a stress test with N agents appending claims for distinct entities in parallel yields a ledger that is exactly the union of all writes — no lost updates, no torn/corrupt records
- Every claim is anchored to immutable evidence (path@commit:line-range with date+confidence) and can be re-verified against a later commit via drift-check (unchanged/moved/changed/deleted/needs-revalidation)
  - honesty: the tool ALONE (no LLM) can take a claim cited at path@commitA:Lx-y and report its status at commitB as unchanged/moved/changed/deleted
- Flows are first-class cross-entity objects: a flow asserted by one entity (dependency, foreign write, event, command) is reconcilable or contestable by the counterpart entity, so collaboration produces agreement not parallel monologues
  - honesty: if Payment asserts 'Invoice reads my status' and Invoice has not corroborated it, the tool lists that flow as UNRECONCILED and shows both the asserting and counterpart entity
- Entity ownership is an explicit claim/lease in the ledger so two agents never silently duplicate work on the same entity
  - honesty: claiming an entity already owned by another agent is rejected or flagged by the tool, never silently accepted as a duplicate
- The CLI is agnostic to deployment topology: identical behavior whether driven by subagents of one orchestrator or independent agents in separate sessions; and the schema must not be hard-bound to a single repo root, so a future 'one level up' view across multiple repos from outside stays possible
  - honesty: the .dominion/ ledger from N subagents under one orchestrator is identical in shape to one from N independent sessions, and no schema field encodes an absolute single-repo path that would block a future multi-repo index

## Honesty conditions

- the end-to-end loop runs on a real monolith: >=2 entity agents each claim an entity, write cited claims+flows to one shared ledger, the tool reports every cross-entity conflict, and drift-check correctly reclassifies claims after a synthetic commit
- a real agent or subagent can drive the full claim->interrogate->flow->reconcile loop using ONLY the CLI's documented verbs, and the human architect can read the resulting reports/ledger without running an LLM
- the union of per-entity outputs forms one coherent decomposition view (entities + reconciled flows + roadmap) in which every boundary claim carries evidence, and re-running after a commit reports which claims went stale
- without the tool, a decomposition writeup has no machine-checkable link from a boundary claim to the code, so there is no mechanical way to tell whether it is stale after a commit
- a claim record lacking source+commit+date+confidence is rejected or flagged invalid by the tool — provenance is enforced, not optional
- no tool code path invokes an LLM or makes a boundary judgment; every command's output is a pure function of the ledger files + git, reproducible across runs
- a test exercises 2 agents on 2 entities producing a conflict the tool reports, plus a drift-check after a commit that flips at least one claim's status — all observable from CLI output

## Success signals

- two or more agents each own a distinct entity, write claims and flows concurrently without clobbering each other, the tool surfaces every cross-entity conflict (foreign writes, duplicated state, contested flows), and drift-check flags which claims went stale after a new commit

## Scope / boundaries

- the tool is a deterministic ledger + evidence verifier, NOT a reasoning engine: it records, reconciles, and re-checks claims/flows; it does not decide boundaries or rewrite code — agents reason, the tool anchors facts

## Non-goals

- v0 does not generate a microservices migration plan, does not assume each entity becomes a service, and does not auto-rewrite the monolith — module-first, service-later
- the tool does not itself run/spawn the agents or call an LLM — it is the CLI substrate any agent process (mesh peer or subagent) invokes

## Assumptions

- Flow assertions live INSIDE each entity's own file (an entity asserts its own outgoing deps/events/foreign-writes/consumed-events); cross-entity reconciliation is a READ-time cross-reference across entity files, so there is no shared writable file and no cross-agent write contention. Any aggregated flows view is a derived projection written by a single reconcile pass.

## Decisions

- Ledger storage = per-entity files: .dominion/entities/<Entity>.json with exactly one owning agent each, plus a separate cross-entity flows store; no cross-entity write contention by construction
- Evidence provenance = native minimal ledger now (zero third-party runtime deps), with the evidence schema matched to citation-cli/cite + agenda so later integration is a no-op
- The CLI is an agent-agnostic, passive file-based substrate (per-entity files + entity lease + read-only status/next-move verb); v0 reference driver is an orchestrator spawning one subagent per entity, and the tool does NOT depend on who the writers are
- Every evidence record carries commit hash + commit date (alongside path and line range), independent of anchor granularity

## Hard questions

- risk: a single shared JSONL needs atomic appends; naive concurrent writes interleave and corrupt lines
- risk: a single shared JSONL needs atomic appends; naive concurrent writes can interleave and corrupt lines
- line ranges are brittle under refactor — do we anchor to symbol/function names with line ranges as best-effort, or pure line ranges?
- what counts as 'reconciled' — both entities asserting the same flow, or independent evidence on each side?

## Open / follow-up

- Operating across MULTIPLE repos from an external vantage ('one level up') is out of scope for v0; v0 targets a single repo root, but the schema must not preclude it (see c19).

## Parked unknowns (non-blocking)

These do not block a buildable v0; each has a sane default, to be revisited.

- **Anchor granularity** (v1): pure line ranges vs symbol/function anchor (best-effort lines) vs content hash. v0 default = `path@commit:lines` + commit-date; symbol-anchoring is a drift-resilience enhancement to decide later.
- **Writer identity** (v2): subagents of one orchestrator vs independent agents in separate sessions. Deliberately left open — the file+lease substrate supports both (enforced by requirement c19); choose per-deployment.
