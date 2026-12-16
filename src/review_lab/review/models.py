"""The JSON shape that the model must answer in."""

from typing import Literal

from pydantic import BaseModel, Field

from review_lab.findings import Severity


class DraftFinding(BaseModel):
    """One finding of the model."""

    severity: Severity
    agent: Literal["security", "style", "performance"]
    line: int | None = None
    rule: str = Field(min_length=1, max_length=80)
    message: str = Field(min_length=1)


class ReviewDraft(BaseModel):
    """The answer of the model: a PR comment and its own findings."""

    summary: str = Field(min_length=1)
    findings: list[DraftFinding] = []
