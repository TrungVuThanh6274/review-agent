from pathlib import Path

from langgraph.types import Command

from review_agent.graph import build_graph
from review_agent.model import FakeModel
from review_agent.schema import Finding, ReviewFindings

SAMPLE = (Path(__file__).parent / "sample_diff.txt").read_text(encoding="utf-8")


def run(model, diff, decisions=None):
    """Drive the whole graph end-to-end: invoke, answer the human gate at the interrupt with
    `decisions` (default accept-all), and return the final state. Mirrors what cli.py does."""
    graph = build_graph(model)
    config = {"configurable": {"thread_id": "test"}}
    result = graph.invoke({"diff_text": diff}, config)
    if result.get("__interrupt__"):
        n = len(result["__interrupt__"][0].value["findings"])
        result = graph.invoke(Command(resume=decisions or [True] * n), config)
    return result


def test_unanchored_ai_finding_is_dropped():
    """Trust boundary: an AI finding on a real changed line (14) survives; one on a line that
    isn't in the diff (999) is dropped as a hallucinated location before any human sees it."""
    out = ReviewFindings(findings=[
        Finding(file="billing/invoice.py", line=14, severity="high", category="correctness", rationale="real", suggestion="x"),
        Finding(file="billing/invoice.py", line=999, severity="high", category="correctness", rationale="phantom", suggestion="x"),
    ])
    record = run(FakeModel(out), SAMPLE)["run_record"]
    ai_lines = [f["line"] for f in record["findings"] if f["source"] == "ai"]
    assert 14 in ai_lines and 999 not in ai_lines


def test_gate_reject_removes_a_finding():
    """Human gate is real: rejecting one of the three findings leaves 2 accepted of 3 found —
    the engineer's decision actually changes what gets emitted."""
    record = run(FakeModel(), SAMPLE, decisions=[True, True, False])["run_record"]
    assert record["findings_total"] == 3 and record["accepted"] == 2


def test_empty_diff_fails_closed_with_a_reason():
    """Fail closed: an empty/unparseable diff sets a closed-list failure and a "did not complete"
    message instead of crashing or emitting an empty review."""
    result = run(FakeModel(), "")
    assert result["run_record"]["failure"] == "empty_or_invalid_diff"
    assert "did not complete" in result["comment"]


def test_fake_output_satisfies_the_live_schema():
    """The mock can't drift from the real contract: its canned output is a valid ReviewFindings
    with anchored line numbers — the same shape a live model must return."""
    out = FakeModel().structured("")
    assert isinstance(out, ReviewFindings) and all(f.line for f in out.findings)


class _Raises:
    name = "stub"

    def structured(self, prompt):
        raise RuntimeError("provider down")


class _Junk:
    name = "stub"

    def structured(self, prompt):
        return {"not": "a model"}


def test_token_count_flows_into_run_record():
    """A model that reports usage surfaces `tokens` in the run record; the offline mock reports None."""
    class Counting:
        name = "stub"
        tokens = 1234

        def structured(self, prompt):
            return FakeModel().structured(prompt)

    assert run(Counting(), SAMPLE)["run_record"]["tokens"] == 1234
    assert run(FakeModel(), SAMPLE)["run_record"]["tokens"] is None


def test_model_crash_becomes_a_closed_list_reason():
    """Resilience: a model that raises is caught and turned into `model_unavailable`, never a
    crash — the exact failure mode the original bot had. No finding is emitted."""
    result = run(_Raises(), SAMPLE)
    assert result["run_record"]["failure"] == "model_unavailable"
    assert "did not complete" in result["comment"]


def test_malformed_model_output_becomes_invalid_output():
    """Resilience: output with no `.findings` (here a bare dict) is rejected as `invalid_output`
    at the structured-output boundary rather than propagated into the review."""
    result = run(_Junk(), SAMPLE)
    assert result["run_record"]["failure"] == "invalid_output"
    assert "did not complete" in result["comment"]
