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
    agent: Literal["security", "style", "performance"]
    line: int | None = None
    rule: str
    message: str


class AnalyzerStep(BaseModel):
    agent: str
    findings: int
    seconds: float
    error: str | None = None


class ReviewResult(BaseModel):
    status: Literal["success"] = "success"
    # Written by the LLM agents: a summary of the findings for a PR comment.
    review: str
    model: str
    # From the analyzers (bandit, pylint, AST), not from the LLM.
    findings: list[Finding]
    steps: list[AnalyzerStep]
