import tempfile
from pathlib import Path

from review_lab.findings import FindingCollector, Severity


def test_nested_loops_are_a_performance_finding():
    code = "for a in range(3):\n    for b in range(3):\n        print(a, b)\n"
    findings = FindingCollector().performance(code)
    assert [(f.rule, f.line, f.severity) for f in findings] == [
        ("nested-loop", 1, Severity.MEDIUM)
    ]


def test_invalid_code_is_reported_not_raised():
    findings = FindingCollector().performance("def broken(:\n")
    assert findings[0].rule == "syntax-error"


def test_temporary_files_are_removed():
    before = set(Path(tempfile.gettempdir()).glob("*.py"))
    FindingCollector().style("x = 1\n")
    assert set(Path(tempfile.gettempdir()).glob("*.py")) <= before
