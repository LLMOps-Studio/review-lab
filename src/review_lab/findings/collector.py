"""Runs bandit, pylint and an AST check on a code change.

These rows come from the tools, not from the model. The model adds its own
rows with source "llm" (review.Reviewer).
pylint (GPL-2.0) and bandit run as separate programs; they are not
imported.
"""

import ast
import json
import os
import subprocess
import tempfile
import time
from collections.abc import Callable
from typing import ClassVar

from .models import AnalyzerStep, Finding, Severity


class FindingCollector:
    PYLINT_SEVERITY: ClassVar[dict[str, Severity]] = {
        "fatal": Severity.HIGH,
        "error": Severity.HIGH,
        "warning": Severity.MEDIUM,
        "refactor": Severity.LOW,
        "convention": Severity.LOW,
        "info": Severity.LOW,
    }
    TIMEOUT_S: ClassVar[int] = 60

    def collect(self, code: str) -> tuple[list[Finding], list[AnalyzerStep]]:
        findings: list[Finding] = []
        steps: list[AnalyzerStep] = []
        analyzers: list[tuple[str, Callable[[str], list[Finding]]]] = [
            ("security", self.security),
            ("style", self.style),
            ("performance", self.performance),
        ]
        for agent, analyzer in analyzers:
            started = time.perf_counter()
            try:
                found = analyzer(code)
                error = None
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                found, error = [], str(exc)
            findings += found
            steps.append(
                AnalyzerStep(
                    agent=agent,
                    findings=len(found),
                    seconds=round(time.perf_counter() - started, 3),
                    error=error,
                )
            )
        order = list(Severity)
        findings.sort(key=lambda item: (order.index(item.severity), item.line or 0))
        return findings, steps

    def security(self, code: str) -> list[Finding]:
        report = json.loads(self._run(["bandit", "-q", "-f", "json"], code) or "{}")
        return [
            Finding(
                severity=Severity(issue["issue_severity"].lower()),
                agent="security",
                source="bandit",
                line=issue.get("line_number"),
                rule=issue["test_id"],
                message=issue["issue_text"],
            )
            for issue in report.get("results", [])
        ]

    def style(self, code: str) -> list[Finding]:
        output = self._run(
            ["pylint", "--output-format=json", "--rcfile=/dev/null"], code
        )
        return [
            Finding(
                severity=self.PYLINT_SEVERITY.get(item["type"], Severity.LOW),
                agent="style",
                source="pylint",
                line=item.get("line"),
                rule=item["symbol"],
                message=item["message"],
            )
            for item in json.loads(output or "[]")
        ]

    def performance(self, code: str) -> list[Finding]:
        try:
            tree = ast.parse(code)
        except SyntaxError as exc:
            return [
                Finding(
                    severity=Severity.HIGH,
                    agent="performance",
                    source="ast",
                    line=exc.lineno,
                    rule="syntax-error",
                    message=f"The code does not parse: {exc.msg}",
                )
            ]
        findings = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.For, ast.While)) and any(
                child is not node and isinstance(child, (ast.For, ast.While))
                for child in ast.walk(node)
            ):
                findings.append(
                    Finding(
                        severity=Severity.MEDIUM,
                        agent="performance",
                        source="ast",
                        line=node.lineno,
                        rule="nested-loop",
                        message="A loop holds another loop: O(n^2) or worse.",
                    )
                )
        return findings

    def _run(self, command: list[str], code: str) -> str:
        """Runs a tool on the code in a temporary file and removes the file."""
        handle, path = tempfile.mkstemp(suffix=".py")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(code)
            result = subprocess.run(
                [*command, path],
                capture_output=True,
                text=True,
                timeout=self.TIMEOUT_S,
                check=False,
            )
            return result.stdout
        finally:
            os.unlink(path)
