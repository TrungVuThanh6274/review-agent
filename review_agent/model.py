"""The model seam: one interface behind a deterministic fake (tests/CI) and the real providers
(--live), so swapping the model — or reusing this skeleton for another agent — is a one-line choice."""

import os
from typing import Protocol

from review_agent.schema import Finding, ReviewFindings

# The prompt forbids mechanical lint so the AI doesn't duplicate the DET rules (parse.rule_findings).
REVIEW_PROMPT = """You are a senior engineer reviewing a pull request. Below are ONLY the added
lines of a diff, each prefixed with the line number you must cite (e.g. `L14:`).

Report issues that need human judgement: logic errors, changed semantics, risky interactions
between changes, security and data-loss risks. Do NOT report mechanical lint (bare excepts,
hardcoded secrets) — those are handled separately. Every finding must cite one of the Lxx line
numbers shown. If nothing is wrong, return an empty list.

ADDED LINES:
{diff}
"""


class ModelClient(Protocol):
    """The seam every provider implements: give a prompt, get a validated ReviewFindings back."""

    name: str
    tokens: int | None  # total tokens of the last structured() call; None when not measured (the mock)

    def structured(self, prompt: str) -> ReviewFindings: ...


class FakeModel:
    """Returns canned, schema-valid findings — no network, no key. Ignores the prompt on purpose;
    determinism comes from fixed (or test-injected) findings. This is what makes CI offline."""

    name = "fake"
    tokens = None

    def __init__(self, findings: ReviewFindings | None = None):
        self._findings = findings

    def structured(self, _: str) -> ReviewFindings:
        if self._findings is not None:
            return self._findings
        return ReviewFindings(findings=[
            Finding(
                file="billing/invoice.py", line=14, severity="high",
                category="correctness",
                rationale="total() now folds in tax, but apply_discount still multiplies self.total(), so the discount silently applies to a tax-inclusive amount — the discount's meaning changed.",
                suggestion="Decide whether discounts apply pre- or post-tax and compute from the pre-tax subtotal explicitly.",
            ),
            Finding(
                file="billing/invoice.py", line=40, severity="medium",
                category="security",
                rationale="CSV is written with an unescaped f-string; an id or total containing a comma, quote or newline corrupts the file or enables CSV injection.",
                suggestion="Use the csv module (csv.writer) which quotes fields correctly.",
            ),
        ])


# provider -> (key env, model-override env, default model id); a new provider is a row, not a class.
_PROVIDERS = {
    "anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "claude-sonnet-4-5-20250929"),
    "openai": ("OPENAI_API_KEY", "OPENAI_MODEL", "gpt-4o-mini"),
}


class LiveModel:
    """Real provider adapter, built only for --live. One class for every provider in _PROVIDERS;
    fails closed with a clear message when the key is missing — before importing the optional lib."""

    def __init__(self, provider: str):
        key_env, model_env, default = _PROVIDERS[provider]
        # key check before the import, so --live fails closed even if the optional package isn't installed
        if not os.environ.get(key_env):
            raise RuntimeError(
                "%s is not set — cannot run --live --provider %s. "
                "Set it, or omit --live to use the deterministic mock." % (key_env, provider)
            )
        self.name = os.environ.get(model_env, default)
        # timeout so a hung provider raises (→ model_unavailable) instead of stalling the CLI for minutes
        if provider == "anthropic":
            from langchain_anthropic import ChatAnthropic  # imported lazily: optional dep, only for --live

            llm = ChatAnthropic(model=self.name, temperature=0, timeout=30)
        else:
            from langchain_openai import ChatOpenAI

            llm = ChatOpenAI(model=self.name, temperature=0, timeout=30)
        self._llm = llm.with_structured_output(ReviewFindings, include_raw=True)
        self.tokens = None

    def structured(self, prompt: str) -> ReviewFindings:
        # include_raw=True → {"raw", "parsed", ...}; the raw AIMessage carries usage_metadata, the parsed object doesn't.
        result = self._llm.invoke(prompt)
        usage = getattr(result["raw"], "usage_metadata", None)
        self.tokens = usage.get("total_tokens") if usage else None
        return result["parsed"]
