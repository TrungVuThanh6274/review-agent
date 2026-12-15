# review-agent

A bounded, human-gated code-review agent. It parses a PR diff deterministically, runs **one**
structured AI pass, validates and ranks the result, and asks an engineer to **accept or reject**
each finding before anything is emitted.

It is built as a **reusable agent skeleton** — PR review is just instance #1.

```mermaid
flowchart LR
    A[Diff] --> B[Parse diff]
    B --> C[LLM review]
    C --> D[Validate + rank<br/>drop unanchored · dedupe]
    B -- rule checks --> D
    D -- findings --> E{Human gate<br/>accept / reject}
    D -- none --> G[Render comment<br/>+ run record]
    E --> G
    B -. empty / invalid .-> G
    C -. model error / timeout .-> G

    classDef det fill:#e8f0fe,stroke:#4a6fa5,color:#1a1a1a
    classDef ai fill:#fff4e5,stroke:#c27c0e,color:#1a1a1a
    classDef human fill:#e6f4ea,stroke:#2e7d32,color:#1a1a1a
    class B,D,G det
    class C ai
    class E human
```

*Legend: blue = deterministic · orange = model · green = human. The one orange node is the only AI step; every path funnels through the blue trust-boundary and the green human gate before anything is written.*

## Why this, and not "harden the prompt"

The inherited `review_bot.py` (kept in [`legacy/`](legacy/review_bot.py)) is a single LLM call on
a raw diff that prints prose, with a hardcoded API key. The problem isn't the prompt — it's the
**shape**. Single-shot, context-free diff review is low-signal and unaccountable: no structure, no
validation, no way for a human to act on it, and it silently duplicates what a linter already
knows.

So I **redirected the shape** rather than hardening the bot: a deterministic pipeline with the LLM
as one bounded, schema-validated step, and a human as the final gate. That shape is the thing
RightShip actually needs repeatedly — a security-review agent, a test-plan agent, a grooming agent
are all the *same skeleton* with a different schema, rules and prompt. This repo is the skeleton,
proven on the case I was handed.

## Deterministic vs. AI — the explicit split

Every step is deliberately one or the other. The rule of thumb: **if a regex can nail it with high
precision, don't pay a model for it; reserve the model for judgement no rule can express.**

| Step | Det / AI / Human | Why |
|---|---|---|
| parse diff → anchored hunks | **Det** ([`parse.py`](review_agent/parse.py)) | mechanical; also tolerant — the given `sample_diff.txt` has wrong `@@` counts, so line numbers are *walked*, not trusted |
| rule checks — `except/pass`, broad `except`, hardcoded secrets | **Det** | known anti-patterns, high precision, **zero tokens** |
| semantic review — logic, changed semantics, risky interactions | **AI** ([`model.py`](review_agent/model.py)) | needs judgement, e.g. "`total()` now includes tax, so the discount in `apply_discount` silently changed meaning" |
| validate / anchor / dedupe / rank | **Det** ([`graph.py`](review_agent/graph.py)) | trust boundary: any AI finding not citing a changed line is **dropped** |
| accept / reject | **Human** (LangGraph `interrupt`) | AI proposes, the engineer disposes |
| render comment + run record | **Det** ([`render.py`](review_agent/render.py)) | reproducible, auditable artifact |

> **On severity:** a **rule** finding's severity is fixed by the rule; an **AI** finding's severity is
> set by the model — judging severity is itself judgement. The deterministic parts are the *ranking*
> (`SEVERITY_RANK`) and the trust boundary, not the label.
>
> The two design decisions are written up as ADRs (Architecture Decision Records):
> [ADR-0001](docs/adr/0001-linear-single-agent-graph.md) (a linear single agent, not a
> supervisor/deep-agent) and [ADR-0002](docs/adr/0002-human-approval-gate.md) (the human gate,
> default-hold, and the fail-closed matrix).

On `sample_diff.txt` this means the deterministic layer catches the `except/pass` on its own, and
the AI catches the tax/discount interaction and the unescaped-CSV write — a clean demonstration of
the division of labour.

## What's deterministic about trusting the AI

Two guardrails make the non-deterministic step safe to rely on:
1. **Structured output.** The model must return a Pydantic `ReviewFindings` schema
   (`with_structured_output`), not prose — validated at the boundary, carried as plain data through
   the graph.
2. **Line anchoring.** A finding that doesn't cite an actually-changed line is discarded before a
   human ever sees it. (Hallucinated locations don't survive.)

## Run it

```bash
uv sync                      # or: pip install -e .
# interactive gate:
uv run python -m review_agent tests/sample_diff.txt
# non-interactive (CI / demo):
uv run python -m review_agent tests/sample_diff.txt --accept-all
uv run pytest                # 11 tests, offline, no key
```

Nothing hits a network by default — the model is a deterministic **mock**. To use a real model
(Anthropic or OpenAI — the model seam makes the provider a one-line choice):

Put your key in a `.env` file (auto-loaded at startup; already git-ignored) or export it:

```
# .env
OPENAI_API_KEY=sk-...        # OPENAI_MODEL overrides the default (gpt-4o-mini)
ANTHROPIC_API_KEY=sk-...     # ANTHROPIC_MODEL overrides the default id
```

```bash
uv sync --extra live
uv run python -m review_agent tests/sample_diff.txt --live                     # Claude (default)
uv run python -m review_agent tests/sample_diff.txt --live --provider openai   # OpenAI
```

Without the matching key, `--live` **fails closed** with a clear message (exit 2) — it never crashes, and the
original hardcoded-key hole is gone. Each run writes `run_record.json`: model, token usage (live only
— `null` for the mock), rule-vs-AI finding counts, every human decision, and elapsed time — the
audit/observability artifact. It **overwrites** by default; pass `--out` to keep a record per run,
e.g. `--out "run_record_$(date +%s).json"`.

## A skeleton for the catalogue

The graph, the model seam, the accept/reject gate and the run record are **agent-agnostic**. Only
**three things** are PR-review-specific:

- the Pydantic **schema** ([`schema.py`](review_agent/schema.py)),
- the deterministic **rule checks** (`parse.rule_findings`),
- the **prompt** (`model.REVIEW_PROMPT`).

To add the **security-review** or **test-plan** agent, you implement those three; the skeleton is
unchanged.

### Why not a supervisor or a planner/deep agent?

> Full tradeoff in [ADR-0001](docs/adr/0001-linear-single-agent-graph.md).


Deliberately omitted — the task is **bounded** (fixed input, fixed output). A supervisor-worker
orchestrator earns its place one level up, routing *between* catalogue agents; a planner/deep agent
(sub-agents, a virtual filesystem, long-horizon autonomy) earns its place on *open-ended* work like
a developer agent that writes a feature end-to-end. Reaching for either here would be
over-engineering — and choosing the lightest shape that works is the same deterministic-vs-AI
discipline, applied to architecture.

## What I'd do next

- **Repo context (the biggest quality lever).** Retrieve the surrounding file/symbol via embeddings
  (e.g. Azure AI Search) so the model sees more than the diff.
- **Large diffs.** Chunk per-file and map/reduce; today a huge diff is one call.
- **Real integration + injection defence.** Post accepted findings via the GitHub/Azure DevOps API —
  but the anchor check validates *location*, not *content*, so treat findings as untrusted and keep the
  human non-optional before auto-posting ([ADR-0002](docs/adr/0002-human-approval-gate.md)).
- **Evaluation.** A golden set of diffs with known findings → track precision/recall of the AI step
  over time; the run records are already the raw material.
- **Prove reuse.** Stand up a second agent (security-review) on the same skeleton.

## Layout

```
review_agent/
  parse.py     # DET: tolerant diff parser + rule checks
  model.py     # the model seam: ModelClient, FakeModel, LiveModel (table-driven providers); the prompt
  schema.py    # Pydantic findings (validated at the boundary)
  graph.py     # the LangGraph skeleton + the human interrupt
  render.py    # DET: markdown comment, JSON run record, closed-list failures
  cli.py       # drives the graph and the accept/reject gate
tests/         # offline, FakeModel-driven
legacy/        # the inherited review_bot.py, for the before/after
docs/adr/      # design decisions: 0001 (graph shape), 0002 (human gate + fail-closed)
```
