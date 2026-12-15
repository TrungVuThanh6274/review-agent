from pathlib import Path

from review_agent.parse import parse_diff, rule_findings

SAMPLE = (Path(__file__).parent / "sample_diff.txt").read_text(encoding="utf-8")


def test_parses_malformed_sample_and_anchors_added_lines():
    """Tolerant parser: the sample's @@ counts are wrong, so line numbers are walked (not trusted);
    all 10 added lines are anchored, including the tax change (14), except/pass (35), csv write (40)."""
    added, _, _ = parse_diff(SAMPLE)
    nums = {n for _, n, _ in added}
    assert {14, 35, 40} <= nums  # tax change, except/pass, csv write
    assert len(added) == 10  # @@ counts in the sample are wrong; the walker ignores them


def test_rule_catches_swallowed_except_without_a_model():
    """Deterministic rule pulls its weight: the except/pass at line 35 is flagged by a regex rule
    alone, no model involved — the DET half of the split works on its own."""
    added, _, _ = parse_diff(SAMPLE)
    rules = rule_findings(added)
    assert any(f.source == "rule" and f.category == "error-handling" and f.line == 35 for f in rules)


def test_secret_rule_fires_on_hardcoded_key():
    """Secret rule: a hardcoded `api_key = "sk-..."` raises a critical security finding."""
    rules = rule_findings([("x.py", 1, 'api_key = "sk-abcd1234"')])
    assert any(f.category == "security" and f.severity == "critical" for f in rules)


def test_no_false_secret_on_sample():
    """Precision guard: the clean sample triggers no secret finding — the rule doesn't cry wolf."""
    added, _, _ = parse_diff(SAMPLE)
    assert not any(f.category == "security" for f in rule_findings(added))
