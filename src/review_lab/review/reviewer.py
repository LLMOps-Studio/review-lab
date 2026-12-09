"""Reviews a code change with one model call."""

import time
from typing import ClassVar

from langchain_core.messages import HumanMessage, SystemMessage
from llmops_common.config.settings import settings
from pydantic import ValidationError

from review_lab.findings import (
    AnalyzerStep,
    Finding,
    FindingCollector,
    ReviewResult,
    Severity,
)
from review_lab.tracing.langfuse_callbacks import LangfuseCallbacks

from .chat import ChatModels
from .errors import ReviewOutputError
from .models import ReviewDraft


class Reviewer:
    """Runs the analyzers, then asks the model once for a summary and findings.

    The analyzer findings go into the prompt as facts. The model adds only
    the issues that the analyzers did not find; its rows have source "llm".
    """

    SYSTEM: ClassVar[str] = (
        "You are a strict code reviewer. You get a code change and the findings "
        "of static analysis tools (bandit, pylint, an AST check). The tool "
        "findings are facts: do not repeat them and do not contradict them.\n"
        "Answer in JSON with two keys:\n"
        '- "summary": a short markdown PR comment; start with the most severe issue.\n'
        '- "findings": only the issues that the tools did not find. Each has '
        '"severity" (high, medium or low), "agent" (security, style or '
        'performance), "line" (a line number of the code, or null), "rule" '
        '(a short kebab-case name) and "message" (one sentence).\n'
        "Give an empty findings list when you find nothing new."
    )

    def __init__(
        self,
        chat_models: ChatModels | None = None,
        collector: FindingCollector | None = None,
    ) -> None:
        self.chat_models = chat_models or ChatModels()
        self.collector = collector or FindingCollector()

    def review(self, code: str, model: str | None = None) -> ReviewResult:
        findings, steps = self.collector.collect(code)
        started = time.perf_counter()
        draft = self.draft(code, findings, model)
        found = [Finding(source="llm", **item.model_dump()) for item in draft.findings]
        steps.append(
            AnalyzerStep(
                agent="llm",
                findings=len(found),
                seconds=round(time.perf_counter() - started, 3),
            )
        )
        return ReviewResult(
            review=draft.summary,
            model=model or settings.OLLAMA_DEFAULT_MODEL,
            findings=self.ordered(findings + found),
            steps=steps,
        )

    def draft(
        self, code: str, findings: list[Finding], model: str | None
    ) -> ReviewDraft:
        """The one model call. A wrong answer raises ReviewOutputError."""
        facts = "\n".join(
            f"- {f.severity.value} {f.agent} line {f.line}: {f.message} ({f.rule}, {f.source})"
            for f in findings
        )
        prompt = f"Tool findings:\n{facts or 'none'}\n\nCode:\n```\n{code}\n```"
        answer = self.chat_models.get(model).invoke(
            [SystemMessage(content=self.SYSTEM), HumanMessage(content=prompt)],
            config={"callbacks": LangfuseCallbacks.handlers()},
        )
        try:
            return ReviewDraft.model_validate_json(answer.content)
        except ValidationError as exc:
            raise ReviewOutputError(
                f"The model answer is not a review in the expected JSON shape: {exc.errors()[0]['msg']}"
            ) from None

    @staticmethod
    def ordered(findings: list[Finding]) -> list[Finding]:
        """The most severe first, then by line."""
        order = list(Severity)
        return sorted(
            findings, key=lambda item: (order.index(item.severity), item.line or 0)
        )
