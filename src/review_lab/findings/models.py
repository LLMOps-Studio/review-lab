"""Models of the review result."""

from enum import Enum
from typing import Literal

from pydantic import BaseModel


class Severity(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Finding(BaseModel):
    severity: Severity
    # The area of the finding.
    agent: Literal["security", "style", "performance"]
    line: int | None = None
    rule: str
    message: str
    # Who found it: a static analyzer, or the model.
    source: Literal["bandit", "pylint", "ast", "llm"]


class AnalyzerStep(BaseModel):
    agent: str
    findings: int
    seconds: float
    error: str | None = None


class ReviewResult(BaseModel):
    status: Literal["success"] = "success"
    # Written by the model: a summary of the findings for a PR comment.
    review: str
    model: str
    # From the analyzers (bandit, pylint, AST) and from the model; see
    # Finding.source.
    findings: list[Finding]
    steps: list[AnalyzerStep]
