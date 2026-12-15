"""The agent skeleton: a thin linear LangGraph, deterministic except one bounded AI node, with a
human accept/reject interrupt before anything is rendered. Agent-agnostic — a sibling agent swaps
the schema, the rule checks (parse.rule_findings) and the prompt (model.REVIEW_PROMPT), not the graph.
"""

from typing import Optional, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from review_agent.model import REVIEW_PROMPT, ModelClient
from review_agent.parse import annotate, evidence_for, parse_diff, rule_findings
from review_agent.render import build_comment, build_run_record
from review_agent.schema import SEVERITY_RANK


class State(TypedDict, total=False):
    """The pipeline's working memory, threaded node→node. Findings live here as plain dicts
    (not Finding objects) so LangGraph's checkpoint never has to serialize custom types."""

    diff_text: str
    added: list
    changed_lines: dict
    hunks: list
    ai_findings: list
    tokens: Optional[int]
    findings: list
    decisions: list
    accepted: list
    failure: Optional[str]
    comment: str
    run_record: dict


def build_graph(model: ModelClient):
    def node_parse(state: State) -> State:
        """DET entry: parse the diff into anchored lines + hunks; fail closed if nothing is reviewable."""
        added, changed_lines, hunks = parse_diff(state["diff_text"])
        if not added:
            return {"failure": "empty_or_invalid_diff"}
        return {
            "added": added,
            "changed_lines": {f: sorted(v) for f, v in changed_lines.items()},
            "hunks": hunks,
        }

    def node_review(state: State) -> State:
        """The one AI node: a single structured call. Any exception or missing-.findings result
        becomes a closed-list failure, never a crash."""
        prompt = REVIEW_PROMPT.format(diff=annotate(state["added"]))
        try:
            result = model.structured(prompt)
        except Exception:
            return {"failure": "model_unavailable"}
        if result is None or not hasattr(result, "findings"):
            return {"failure": "invalid_output"}
        return {"ai_findings": [f.model_dump() for f in result.findings], "tokens": getattr(model, "tokens", None)}

    def node_validate_rank(state: State) -> State:
        """DET trust boundary: drop AI findings that don't cite a changed line, merge with rules, dedupe, rank."""
        changed = state["changed_lines"]
        ai = []
        for d in state.get("ai_findings", []):
            # a finding that doesn't cite an actually-changed line is a hallucinated location — drop it
            if d["line"] in changed.get(d["file"], []):
                d["source"] = "ai"
                ai.append(d)
        rules = [f.model_dump() for f in rule_findings(state["added"])]
        seen = set()
        findings = []
        for d in rules + ai:  # rules first, so on an exact overlap the deterministic finding wins
            key = (d["file"], d["line"], d["category"])
            if key in seen:
                continue
            seen.add(key)
            d["evidence"] = evidence_for(state["hunks"], d["file"], d["line"])
            findings.append(d)
        findings.sort(key=lambda d: (SEVERITY_RANK[d["severity"]], d["file"], d["line"]))
        return {"findings": findings}

    def node_gate(state: State) -> State:
        """Human-in-the-loop: interrupt() pauses the graph and hands out the findings; the CLI resumes
        with one accept/reject per finding. AI proposes, human disposes."""
        payload = [{"index": i, **{k: d[k] for k in ("file", "line", "severity", "category", "source", "rationale")}}
                   for i, d in enumerate(state["findings"])]
        decisions = interrupt({"findings": payload})
        return {"decisions": list(decisions)}

    def node_render(state: State) -> State:
        """DET output: keep only accepted findings, build the comment + run record.
        decisions is None when no gate ran (a failure, or zero findings)."""
        findings = state.get("findings", [])
        decisions = state.get("decisions")
        accepted = findings if decisions is None else [d for d, keep in zip(findings, decisions) if keep]
        return {
            "accepted": accepted,
            "comment": build_comment(accepted, state.get("failure")),
            "run_record": build_run_record(model.name, findings, decisions, accepted, state.get("failure"), state.get("tokens")),
        }

    graph = StateGraph(State)
    graph.add_node("parse", node_parse)
    graph.add_node("review", node_review)
    graph.add_node("validate_rank", node_validate_rank)
    graph.add_node("gate", node_gate)
    graph.add_node("render", node_render)

    # Linear flow with fail-closed short-circuits: a node that sets `failure` jumps straight to render,
    # and validate_rank skips the human gate when there are no findings. (path_map keeps the graph introspectable.)
    graph.add_edge(START, "parse")
    graph.add_conditional_edges("parse", lambda s: "render" if s.get("failure") else "review", ["review", "render"])
    graph.add_conditional_edges("review", lambda s: "render" if s.get("failure") else "validate_rank", ["validate_rank", "render"])
    graph.add_conditional_edges("validate_rank", lambda s: "gate" if s.get("findings") else "render", ["gate", "render"])
    graph.add_edge("gate", "render")
    graph.add_edge("render", END)

    return graph.compile(checkpointer=MemorySaver())
