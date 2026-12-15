# ADR 0002 — Human approval gate: default-hold and fail-closed

- **Status:** Accepted
- **Deciders:** review-agent author

## Context

The AI node *proposes* findings; it must never *dispose* of them. Nothing should be emitted — and,
once GitHub/Azure DevOps integration lands, nothing should be posted — without a human, and no
failure anywhere in the pipeline should crash the tool or silently emit an empty result. The
inherited bot had neither a gate nor error handling.

## Decision

A dedicated **human gate node** uses LangGraph `interrupt()` to pause the whole graph and hand the
findings out; the CLI resumes the same run with one accept/reject per finding via
`Command(resume=[...])`. AI proposes, the engineer disposes.

**The default when no human is present is HOLD (reject).** Gate behaviour:

| Situation | Behaviour |
|---|---|
| Interactive terminal | prompt per finding: `[y]es / [n]o / [A]ll / [R]eject-all` |
| `--accept-all` / `--reject-all` | explicit skip, accept or reject all |
| Non-interactive (pipe / CI), **no flag** | **HOLD — reject all**; nothing is accepted without a human or an explicit `--accept-all` |

**Every failure is fail-closed** to a closed-list reason (`render.FAILURE_MESSAGES`); the graph
short-circuits straight to `render`, which always says *why* — never a stack trace or a silent empty
output:

| Failure | `run_record.failure` | Exit |
|---|---|---|
| empty / unparseable diff | `empty_or_invalid_diff` | 1 |
| model raises **or** times out (30 s deadline on the live call) | `model_unavailable` | 1 |
| model returns malformed / no `.findings` | `invalid_output` | 1 |
| `--live` with the API key missing | *(RuntimeError before the provider import)* | 2 |
| zero findings after validation | *(no gate; "No issues to report")* | 0 |

## Alternatives considered

- **Default-accept when no human is present** (the conventional "scriptable" default). **Rejected** —
  it makes the gate optional exactly when no human is watching (see the injection limit in Consequences).
  Hence **hold**, not accept.
- **Auto-retry / repair loops on model failure.** Out of scope for a bounded CLI; a closed-list
  reason plus the hold default is enough. Retry/eval is listed as future work.

## Consequences

- **+** Nothing is accepted without a human at the prompt or an explicit flag.
- **+** Every failure is named and auditable in `run_record.json` (`failure`), not a crash.
- **−** The anchor check validates a finding's *location*, not its *content*, so an injected or
  convincingly-wrong finding on a real changed line still passes. **The human gate is the backstop**
  (why the default is hold); content-level defences are mandatory before any auto-post — see the
  README's "What I'd do next".

See also [ADR 0001](0001-linear-single-agent-graph.md) for why the gate is a graph `interrupt()` rather than a bare `input()`.
