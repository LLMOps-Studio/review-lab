import json
import os

import httpx
import requests
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from llmops_common.config.settings import settings
from llmops_common.observability.instrumentation import instrument_app
from pydantic import BaseModel, Field

from review_lab.findings import ReviewResult
from review_lab.review import Reviewer, ReviewOutputError
from review_lab.webhooks import GitHubWebhook

app = FastAPI(
    title="Review Lab - AI Code Reviewer",
    description=(
        "Static analyzers (bandit, pylint, AST) and one model call give typed "
        "findings and a PR comment."
    ),
)
instrument_app(app)

# FIX: CORS middleware was missing entirely -- the browser blocks any
# cross-origin request without it, so the Review Lab tab in the UI
# (served from :5173 or :3000) could never reach this API directly.
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv(
        "CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://localhost:3000"
    ).split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

reviewer = Reviewer()


@app.get("/health")
def health_check():
    """Confirms the laboratory API is up and running."""
    return {"status": "healthy", "service": "review-lab"}


class ReviewRequest(BaseModel):
    code_snippet: str
    pr_url: str | None = None
    # A model name of the gateway; default OLLAMA_DEFAULT_MODEL.
    model: str | None = None
    # Extra rules for the model (e.g. the prompt of an agent version).
    instructions: str | None = Field(default=None, max_length=8000)


def post_github_comment(pr_comments_url: str, comment_body: str):
    """Posts the final AI review back to the GitHub PR."""
    token = os.getenv("GITHUB_TOKEN")
    if not token:
        print("⚠️ GITHUB_TOKEN not set. Skipping actual PR comment posting.")
        return

    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json",
    }
    response = requests.post(
        pr_comments_url, json={"body": comment_body}, headers=headers, timeout=30
    )
    if response.status_code != 201:
        print(f"❌ Failed to post comment: {response.text}")


@app.post("/review")
def review_code(request: ReviewRequest) -> ReviewResult:
    """
    Direct endpoint to submit code for AI review.

    bandit, pylint and an AST check find issues first. Then one model call
    writes the summary and adds the issues that the tools did not find
    (source "llm"). Langfuse traces the call when its keys are set.
    """
    try:
        return reviewer.review(
            request.code_snippet, request.model, request.instructions
        )
    except httpx.TimeoutException:
        raise HTTPException(
            status_code=504,
            detail=(
                f"The model did not answer in {settings.OLLAMA_TIMEOUT_SECONDS} s. "
                "Use a smaller model or set OLLAMA_TIMEOUT_SECONDS."
            ),
        ) from None
    except ReviewOutputError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Review failed: {e!s}")


@app.post("/webhook/github")
async def github_webhook(request: Request, background_tasks: BackgroundTasks):
    """
    GitHub Webhook endpoint (RV-06). Listens for 'pull_request' events,
    extracts the diff, and runs the review pipeline in the background.

    Every event must carry a valid X-Hub-Signature-256 for the secret in
    GITHUB_WEBHOOK_SECRET. Without the secret, the endpoint refuses all
    events (fail closed).
    """
    webhook = GitHubWebhook.from_env()
    if webhook is None:
        raise HTTPException(
            status_code=503,
            detail=f"Webhook disabled: set {GitHubWebhook.SECRET_ENV}.",
        )
    body = await request.body()
    if not webhook.verify(body, request.headers.get(GitHubWebhook.SIGNATURE_HEADER)):
        raise HTTPException(status_code=401, detail="Invalid webhook signature.")
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="Body is not JSON.") from None

    # Only trigger on newly opened Pull Requests
    if payload.get("action") == "opened" and "pull_request" in payload:
        pr_data = payload["pull_request"]
        diff_url = pr_data.get("diff_url", "")
        comments_url = pr_data.get("comments_url", "")
        if not (
            GitHubWebhook.is_diff_url(diff_url)
            and GitHubWebhook.is_api_url(comments_url)
        ):
            raise HTTPException(status_code=422, detail="PR URLs are not GitHub URLs.")

        # The diff download and the review run in the background: GitHub
        # expects a fast answer, and a blocking call here would stop the
        # event loop.
        background_tasks.add_task(process_pr_background, diff_url, comments_url)

        return {"status": "accepted", "message": "PR review task queued."}

    return {"status": "ignored", "message": "Not an opened PR event."}


def process_pr_background(diff_url: str, comments_url: str):
    """Background task: fetch the diff, review it, post the result."""
    code_diff = requests.get(diff_url, timeout=30).text
    try:
        result = reviewer.review(code_diff)
        post_github_comment(
            comments_url, result.review + "\n\n---\n*Review by LLMOps review-lab.*"
        )
    except Exception as e:  # noqa: BLE001
        print(f"Background PR processing failed: {e}")
