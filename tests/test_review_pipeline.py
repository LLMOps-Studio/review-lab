"""The /review endpoint: analyzers plus one model call."""

import json
from unittest.mock import MagicMock, patch

import httpx
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from llmops_common.config.settings import settings

from review_lab.api import app
from review_lab.findings import FindingCollector
from review_lab.review import ChatModels, ReviewDraft, Reviewer

client = TestClient(app)

CODE = "import os\n\ndef run(cmd):\n    os.system(cmd)\n"
ANSWER = {
    "summary": "### Security\\nShell command from input.",
    "findings": [
        {
            "severity": "high",
            "agent": "security",
            "line": 4,
            "rule": "command-injection",
            "message": "The command comes from the caller.",
        }
    ],
}


class FakeChatModels:
    """Answers each call with a fixed text and counts the calls."""

    def __init__(self, content: str) -> None:
        self.model = MagicMock()
        self.model.invoke.return_value = AIMessage(content=content)

    def get(self, name: str | None) -> MagicMock:
        return self.model


class TestReviewer:
    def test_one_model_call(self):
        chat = FakeChatModels(json.dumps(ANSWER))

        result = Reviewer(chat_models=chat).review(CODE)

        assert chat.model.invoke.call_count == 1
        assert result.review.startswith("### Security")

    def test_model_findings_have_source_llm(self):
        result = Reviewer(chat_models=FakeChatModels(json.dumps(ANSWER))).review(CODE)

        llm = [f for f in result.findings if f.source == "llm"]
        assert [(f.rule, f.line) for f in llm] == [("command-injection", 4)]
        assert {f.source for f in result.findings} >= {"llm", "bandit"}
        assert result.steps[-1].agent == "llm"

    def test_tool_findings_go_into_the_prompt(self):
        chat = FakeChatModels(json.dumps(ANSWER))

        Reviewer(chat_models=chat).review(CODE)

        prompt = chat.model.invoke.call_args.args[0][1].content
        assert "bandit" in prompt and "os.system" in prompt

    def test_instructions_extend_the_system_prompt(self):
        chat = FakeChatModels(json.dumps(ANSWER))

        Reviewer(chat_models=chat).review(CODE, instructions="Flag every eval call.")
        Reviewer(chat_models=chat).review(CODE)

        first, second = (
            call.args[0][0].content for call in chat.model.invoke.call_args_list
        )
        assert first.startswith(Reviewer.SYSTEM)
        assert first.endswith("Rules of the team:\nFlag every eval call.")
        assert second == Reviewer.SYSTEM

    def test_most_severe_first(self):
        result = Reviewer(chat_models=FakeChatModels(json.dumps(ANSWER))).review(CODE)

        order = ["high", "medium", "low"]
        ranks = [order.index(f.severity.value) for f in result.findings]
        assert ranks == sorted(ranks)

    def test_chat_client_asks_for_the_draft_schema(self):
        model = ChatModels().get("any-model")

        assert model.format == ReviewDraft.model_json_schema()


class TestReviewEndpoint:
    @patch.object(FindingCollector, "collect", return_value=([], []))
    def test_returns_typed_review(self, _collect):
        with patch(
            "review_lab.api.reviewer.chat_models", FakeChatModels(json.dumps(ANSWER))
        ):
            response = client.post("/review", json={"code_snippet": CODE})

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "success"
        assert data["findings"][0]["source"] == "llm"

    @patch.object(FindingCollector, "collect", return_value=([], []))
    def test_answer_outside_the_schema_is_502(self, _collect):
        with patch(
            "review_lab.api.reviewer.chat_models", FakeChatModels("Looks fine to me.")
        ):
            response = client.post("/review", json={"code_snippet": CODE})

        assert response.status_code == 502
        assert "expected JSON shape" in response.json()["detail"]

    @patch.object(FindingCollector, "collect", return_value=([], []))
    def test_model_timeout_returns_504(self, _collect):
        chat = FakeChatModels("")
        chat.model.invoke.side_effect = httpx.ReadTimeout("timed out")
        with patch("review_lab.api.reviewer.chat_models", chat):
            response = client.post("/review", json={"code_snippet": "x = 1\n"})

        assert response.status_code == 504
        assert "OLLAMA_TIMEOUT_SECONDS" in response.json()["detail"]

    def test_chat_client_has_call_timeout(self):
        assert ChatModels.client_kwargs()["timeout"] == settings.OLLAMA_TIMEOUT_SECONDS
