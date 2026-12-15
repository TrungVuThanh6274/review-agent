"""Deterministic layer: parse a unified diff into anchored added lines + hunks, and run rule checks.

Tolerant by design — real diffs get hand-edited and the @@ counts drift, so line numbers are
walked from the hunk start rather than trusted from the header.
"""

import re

from review_agent.schema import Finding

# group(1) is the NEW-file start line; the ,n/,m counts are ignored so a miscounted diff still parses
HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
FILE_RE = re.compile(r"^\+\+\+ b/(.+)$")
# a hardcoded secret: a `key/secret/token/password = "..."` assignment, or an OpenAI-style `sk-xxxxxxxx` token
SECRET_RE = re.compile(r"""(?i)(api[_-]?key|secret|token|password)\s*=\s*['"]|sk-[A-Za-z0-9]{8}""")


def parse_diff(diff_text):
    """Returns (added, changed_lines, hunks). `added` is [(file, line_no, text)]."""
    added = []           # [(file, new_line_no, text)]
    changed_lines = {}   # file -> set of added line numbers; anchors AI findings later
    hunks = []           # [{file, lines, min, max}]; kept so a finding can show its hunk
    current_file = None
    target_no = 0        # running new-file line number, walked down the hunk
    hunk_lines = None

    for raw in diff_text.splitlines():
        file_match = FILE_RE.match(raw)
        if file_match:
            current_file = file_match.group(1)
            continue
        if raw.startswith("--- ") or raw.startswith("diff ") or raw.startswith("index "):
            continue
        hunk_match = HUNK_RE.match(raw)
        if hunk_match:
            target_no = int(hunk_match.group(1))
            hunk_lines = [raw]
            hunks.append({"file": current_file, "lines": hunk_lines, "min": target_no, "max": target_no})
            continue
        if hunk_lines is None:
            continue
        hunk_lines.append(raw)
        # Walk the new-file line number: +added and context both advance it, -removed does not.
        # The @@ counts are never read, which is why a miscounted (hand-edited) diff still parses.
        if raw.startswith("+"):
            added.append((current_file, target_no, raw[1:]))
            changed_lines.setdefault(current_file, set()).add(target_no)
            hunks[-1]["max"] = target_no
            target_no += 1
        elif raw.startswith("-"):
            continue
        else:
            target_no += 1

    return added, changed_lines, hunks


def evidence_for(hunks, file, line):
    """The hunk containing a line — attached to a finding so a reviewer can verify it in place."""
    for h in hunks:
        if h["file"] == file and h["min"] <= line <= h["max"]:
            return "\n".join(h["lines"])
    return ""


def annotate(added):
    """The diff as the AI sees it: each added line tagged with the line number it must cite."""
    lines = []
    current_file = None
    for file, no, text in added:
        if file != current_file:
            lines.append("\n--- %s ---" % file)
            current_file = file
        lines.append("L%d: +%s" % (no, text))
    return "\n".join(lines)


def rule_findings(added):
    """The deterministic half of the review: high-precision anti-patterns, no model, no tokens.
    These run whether or not the AI step succeeds."""
    findings = []
    for i, (file, no, text) in enumerate(added):
        stripped = text.strip()
        # swallowed exception = an added `except ...:` immediately followed by an added `pass`
        swallowed = (
            stripped.startswith("except")
            and stripped.endswith(":")
            and i + 1 < len(added)
            and added[i + 1][0] == file
            and added[i + 1][2].strip() == "pass"
        )
        if swallowed:
            findings.append(Finding(
                file=file, line=no, severity="high", category="error-handling",
                rationale="This except/pass silently swallows every error, hiding failures and risking data loss.",
                suggestion="Catch a specific exception and handle or log it; never `pass` on a bare except.",
                source="rule",
            ))
        elif re.match(r"except\s+Exception\b", stripped) or stripped == "except:":
            findings.append(Finding(
                file=file, line=no, severity="medium", category="error-handling",
                rationale="Catching broad `Exception` hides unexpected failures and makes bugs hard to trace.",
                suggestion="Catch the specific exception type you expect.",
                source="rule",
            ))
        if SECRET_RE.search(text):
            findings.append(Finding(
                file=file, line=no, severity="critical", category="security",
                rationale="A secret appears hardcoded in source; anyone with repo access can read it.",
                suggestion="Load it from an environment variable or a secrets manager.",
                source="rule",
            ))
    return findings
