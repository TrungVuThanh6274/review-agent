# ADR 0001 — Linear single-agent graph, not a supervisor or deep-agent

- **Status:** Accepted
- **Deciders:** review-agent author

## Context

The inherited `review_bot.py` was a single-shot LLM call on a raw diff. The task is **bounded** —
a fixed input (one unified diff) and a fixed output (a ranked, human-gated list of findings) — but
the JD frames the broader goal as an **agent catalogue on a platform**, with PR review as the first
instance. So the orchestration shape has to be chosen deliberately: light enough for one bounded
task, but reusable enough to be the skeleton siblings share.

## Decision

A thin **linear LangGraph**: `parse → review → validate_rank → gate → render`. One bounded AI node
(`review`); every other node is deterministic. A human `interrupt()` pauses the graph before
anything is rendered. It is a **single agent** — no supervisor routing between workers, no
planner/deep-agent with sub-agents or a virtual filesystem.

The graph is agent-agnostic: a sibling agent (security-review, test-plan) swaps three things — the
Pydantic **schema**, the deterministic **rule checks** (`parse.rule_findings`), and the **prompt**
(`model.REVIEW_PROMPT`) — and reuses the graph, the model seam, the gate, and the run record
unchanged.

## Alternatives considered

- **Plain functions + an `input()` loop (no framework).** Genuinely lighter *for this one task* —
  five calls and a prompt. **Rejected** because the deliverable is the reusable skeleton, and the
  one piece worth not hand-rolling is *pause-for-a-human-then-resume with durable state*: that is
  exactly `interrupt()` + a checkpointer, and it is the substrate the catalogue shares across agents.
- **Supervisor / worker orchestrator.** **Rejected here** — that machinery earns its place one level
  *up*, routing *between* catalogue agents, not inside a single bounded one.
- **Planner / deep-agent** (sub-agents, long-horizon autonomy, virtual FS). **Rejected** — it fits
  *open-ended* work (e.g. a developer agent writing a feature end-to-end); this task is bounded.

## Consequences

- **+ Reuse.** New agents implement three small parts; the skeleton is untouched.
- **+ A real HITL primitive.** `interrupt()` / `Command(resume=...)` with a checkpointer, not a flag.
- **+ Introspectable.** The graph renders (`draw_mermaid`) and each node is labelled DET/AI/HUMAN.
- **− Heavier than a five-call function chain for this one task** — the honest cost, and the step we'd
  drop first if the catalogue never materialized.
- **− `MemorySaver` is in-process**, so a killed process cannot resume. Acceptable for a stateless
  CLI; swap for `SqliteSaver` if cross-restart resume is ever wanted.

See also [ADR 0002](0002-human-approval-gate.md) for the gate and fail-closed behaviour this graph enables.
