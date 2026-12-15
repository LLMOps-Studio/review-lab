import json
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from review_lab.api import app
from review_lab.webhooks import GitHubWebhook

# Initialize FastAPI Test Client
client = TestClient(app)
SECRET = "test-webhook-secret"


class SignedWebhook:
    """Posts a webhook body with the signature GitHub would send."""

    @staticmethod
    def post(payload: dict, secret: str = SECRET):
        body = json.dumps(payload).encode()
        signature = GitHubWebhook(secret).signature(body)
        return client.post(
            "/webhook/github",
            content=body,
            headers={
                "Content-Type": "application/json",
                GitHubWebhook.SIGNATURE_HEADER: signature,
            },
        )


@pytest.fixture(autouse=True)
def webhook_secret(monkeypatch):
    monkeypatch.setenv(GitHubWebhook.SECRET_ENV, SECRET)


def test_health_check():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "review-lab"}


def test_review_missing_code_snippet_returns_422():
    """The request body requires code_snippet; omitting it should fail validation, not 500."""
    response = client.post("/review", json={})
    assert response.status_code == 422


@patch("review_lab.api.review_graph.invoke")
def test_review_pipeline_failure_returns_500(mock_invoke):
    """If the LangGraph pipeline raises, the API should surface a 500 with the error detail, not crash."""
    mock_invoke.side_effect = RuntimeError("agent routing exploded")

    response = client.post("/review", json={"code_snippet": "print(1)"})

    assert response.status_code == 500
    assert "agent routing exploded" in response.json()["detail"]


def test_webhook_ignores_non_opened_events():
    """Only newly-opened PRs should trigger a review; other actions must be a no-op, not an error."""
    payload = {"action": "closed", "pull_request": {}}

    response = SignedWebhook.post(payload)

    assert response.status_code == 200
    assert response.json() == {
        "status": "ignored",
        "message": "Not an opened PR event.",
    }


def test_webhook_missing_pull_request_is_ignored():
    """A payload with no pull_request key (e.g. a non-PR webhook event) must also be a no-op."""
    response = SignedWebhook.post({"action": "opened"})

    assert response.status_code == 200
    assert response.json()["status"] == "ignored"


@patch("review_lab.api.post_github_comment")
@patch("review_lab.api.review_graph.invoke")
@patch("review_lab.api.requests.get")
def test_webhook_opened_pr_queues_review(mock_get, mock_invoke, mock_post_comment):
    """An opened-PR webhook should fetch the diff, queue the review, and respond immediately (202-style accept)."""
    mock_diff_response = MagicMock()
    mock_diff_response.text = "diff --git a/foo.py b/foo.py"
    mock_get.return_value = mock_diff_response
    mock_invoke.return_value = {"final_review": "Looks fine."}

    payload = {
        "action": "opened",
        "pull_request": {
            "diff_url": "https://api.github.com/repos/x/y/pulls/1.diff",
            "comments_url": "https://api.github.com/repos/x/y/issues/1/comments",
        },
    }

    response = SignedWebhook.post(payload)

    assert response.status_code == 200
    assert response.json() == {
        "status": "accepted",
        "message": "PR review task queued.",
    }
    # The background task runs synchronously under TestClient, so by the
    # time the request returns, the diff was fetched and the pipeline ran.
    mock_get.assert_called_once_with(
        "https://api.github.com/repos/x/y/pulls/1.diff", timeout=30
    )
    mock_invoke.assert_called_once()
    mock_post_comment.assert_called_once()


OPENED = {
    "action": "opened",
    "pull_request": {
        "diff_url": "https://github.com/x/y/pull/1.diff",
        "comments_url": "https://api.github.com/repos/x/y/issues/1/comments",
    },
}


class TestWebhookSignature:
    def test_without_a_secret_the_webhook_is_off(self, monkeypatch):
        monkeypatch.delenv(GitHubWebhook.SECRET_ENV)
        assert SignedWebhook.post(OPENED).status_code == 503

    def test_unsigned_event_is_refused(self):
        response = client.post("/webhook/github", json=OPENED)
        assert response.status_code == 401

    def test_signature_of_another_secret_is_refused(self):
        assert SignedWebhook.post(OPENED, secret="guess").status_code == 401

    def test_changed_body_is_refused(self):
        body = json.dumps(OPENED).encode()
        signature = GitHubWebhook(SECRET).signature(body)
        changed = body.replace(b"x/y", b"a/b")
        response = client.post(
            "/webhook/github",
            content=changed,
            headers={GitHubWebhook.SIGNATURE_HEADER: signature},
        )
        assert response.status_code == 401

    @patch("review_lab.api.requests.get")
    def test_urls_outside_github_are_refused(self, mock_get):
        """The token must never go to a host from the payload."""
        for field, url in (
            ("comments_url", "https://evil.example/collect"),
            ("diff_url", "http://github.com/x/y/pull/1.diff"),
            ("comments_url", "https://api.github.com@evil.example/x"),
        ):
            payload = {
                "action": "opened",
                "pull_request": {**OPENED["pull_request"], field: url},
            }
            assert SignedWebhook.post(payload).status_code == 422, url
        mock_get.assert_not_called()

    def test_known_signature(self):
        """The example of the GitHub documentation."""
        webhook = GitHubWebhook("It's a Secret to Everybody")
        header = (
            "sha256=757107ea0eb2509fc211221cce984b8a37570b6d" "7586c22c46f4379c8b043e17"
        )
        assert webhook.verify(b"Hello, World!", header)
        assert not webhook.verify(b"Hello, World!", header.upper())
        assert not webhook.verify(b"Hello, World!", None)


@patch("review_lab.api.review_graph.invoke")
def test_review_returns_tool_findings_and_the_agent_summary(mock_invoke):
    mock_invoke.return_value = {"final_review": "Block this change."}
    code = (
        "import sqlite3\n"
        "def get_user(name):\n"
        "    conn = sqlite3.connect('app.db')\n"
        "    q = f\"SELECT * FROM users WHERE name = '{name}'\"\n"
        "    return conn.execute(q).fetchall()\n"
    )

    response = client.post("/review", json={"code_snippet": code, "model": "phi3:mini"})

    assert response.status_code == 200
    data = response.json()
    assert data["review"] == "Block this change."
    assert data["model"] == "phi3:mini"
    assert {"security", "style", "performance", "supervisor"} == {
        s["agent"] for s in data["steps"]
    }
    sql = [f for f in data["findings"] if f["rule"] == "B608"]
    assert sql and sql[0]["line"] == 4
    assert mock_invoke.call_args.args[0]["model"] == "phi3:mini"
    assert mock_invoke.call_args.kwargs["config"]["callbacks"] == []
