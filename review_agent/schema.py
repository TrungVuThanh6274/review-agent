"""Structured output the AI review step must return. Validated with pydantic at the boundary;
the graph then carries findings as plain dicts (model_dump) so nothing custom hits the checkpoint."""

from typing import Literal

from pydantic import BaseModel, Field

Severity = Literal["critical", "high", "medium", "low"]
Category = Literal["correctness", "security", "error-handling", "data-loss", "maintainability", "style"]

SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


class Finding(BaseModel):
    """One review item. `source` records whether a rule or the AI raised it; `evidence` (the hunk)
    is filled in later by the pipeline, not the model."""

    file: str
    line: int = Field(description="A line number that is an added (+) line in the diff.")
    severity: Severity
    category: Category
    rationale: str = Field(description="Why this is a problem, one or two sentences.")
    suggestion: str = Field(description="A concrete fix.")
    source: Literal["ai", "rule"] = "ai"
    evidence: str = ""


class ReviewFindings(BaseModel):
    """The exact shape the AI must return (via with_structured_output) — a list, possibly empty."""

    findings: list[Finding]
