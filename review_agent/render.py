"""Deterministic output: a markdown review comment and a JSON run record. Also the closed failure list."""

# The closed failure list: a failed run always says why, never a silent empty output or a stack trace.
FAILURE_MESSAGES = {
    "empty_or_invalid_diff": "No reviewable changes found — the input was empty or not a parseable diff.",
    "model_unavailable": "The review model was unavailable. Nothing was posted; try again shortly.",
    "invalid_output": "The model returned output that could not be validated after retries. Nothing was posted.",
}


def build_comment(accepted, failure):
    """The human-facing review: one section per accepted finding, each with its evidence hunk folded in."""
    if failure:
        return "Review did not complete: %s" % FAILURE_MESSAGES[failure]
    if not accepted:
        return "No issues to report on the changed lines."
    parts = ["## Review — %d issue(s)\n" % len(accepted)]
    for f in accepted:
        parts.append("### `%s` — %s / %s (L%d) · _%s_" % (
            f["file"], f["severity"], f["category"], f["line"], f["source"]))
        parts.append(f["rationale"])
        parts.append("**Suggestion:** %s" % f["suggestion"])
        if f["evidence"]:
            parts.append("<details><summary>evidence</summary>\n\n```diff\n%s\n```\n</details>" % f["evidence"])
        parts.append("")
    return "\n".join(parts)


def build_run_record(model_name, findings, decisions, accepted, failure, tokens=None):
    """The audit artifact: which model ran, its token usage (live only; None for the mock), rule-vs-AI
    counts, and every human decision."""
    return {
        "model": model_name,
        "tokens": tokens,
        "failure": failure,
        "findings_total": len(findings),
        "findings_rule": sum(1 for f in findings if f["source"] == "rule"),
        "findings_ai": sum(1 for f in findings if f["source"] == "ai"),
        "accepted": len(accepted),
        "decisions": decisions,
        "findings": findings,
    }
