import json
import os
import time

import httpx
import requests
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from llmops_common.config.settings import settings
from llmops_common.observability.instrumentation import instrument_app
from pydantic import BaseModel

from review_lab.agents.graph import build_review_graph
from review_lab.findings import AnalyzerStep, FindingCollector, ReviewResult
from review_lab.tracing.langfuse_callbacks import LangfuseCallbacks
from review_lab.webhooks import GitHubWebhook

app = FastAPI(
    title="Review Lab - Multi-Agent AI Code Reviewer",
    description="LangGraph powered supervisor agent for automated PR reviews."
)
instrument_app(app)

# FIX: CORS middleware was missing entirely -- the browser blocks any
# cross-origin request without it, so the Review Lab tab in the UI
# (served from :5173 or :3000) could never reach this API directly.
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv(
        "CORS_ALLOWED_ORIGINS",
        "http://localhost:5173,http://localhost:3000"
    ).split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize the LangGraph workflow
review_graph = build_review_graph()

@app.get("/health")
def health_check():
    """Confirms the laboratory API is up and running."""
    return {"status": "healthy", "service": "review-lab"}

class ReviewRequest(BaseModel):
    code_snippet: str
    pr_url: str | None = None
    # A model name of the gateway; default OLLAMA_DEFAULT_MODEL.
    model: str | None = None

def post_github_comment(pr_comments_url: str, comment_body: str):
    """Posts the final AI review back to the GitHub PR."""
    token = os.getenv("GITHUB_TOKEN")
    if not token:
        print("⚠️ GITHUB_TOKEN not set. Skipping actual PR comment posting.")
        return
        
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json"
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

    The findings table comes from bandit, pylint and an AST check; the LLM
    agents write the summary. Langfuse traces the agents when its keys are
    set.
    """
    findings, steps = FindingCollector().collect(request.code_snippet)
    initial_state = {
        "messages": [],
        "code_snippet": request.code_snippet,
        "next_agent": "supervisor",
        "final_review": "",
        "tool_findings": "\n".join(
            f"- {f.severity.value} {f.agent} line {f.line}: {f.message} ({f.rule})"
            for f in findings
        ),
    }
    if request.model:
        initial_state["model"] = request.model

    started = time.perf_counter()
    try:
        result = review_graph.invoke(
            initial_state, config={"callbacks": LangfuseCallbacks.handlers()}
        )
    except httpx.TimeoutException:
        raise HTTPException(
            status_code=504,
            detail=(
                f"The model did not answer in {settings.OLLAMA_TIMEOUT_SECONDS} s. "
                "Use a smaller model or set OLLAMA_TIMEOUT_SECONDS."
            ),
        ) from None
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Review pipeline failed: {e!s}")
    steps.append(
        AnalyzerStep(
            agent="supervisor",
            findings=len(findings),
            seconds=round(time.perf_counter() - started, 3),
        )
    )
    return ReviewResult(
        review=result.get("final_review") or "No review generated.",
        model=request.model or settings.OLLAMA_DEFAULT_MODEL,
        findings=findings,
        steps=steps,
    )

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
        if not (GitHubWebhook.is_diff_url(diff_url) and GitHubWebhook.is_api_url(comments_url)):
            raise HTTPException(status_code=422, detail="PR URLs are not GitHub URLs.")
        
        # The diff download and the agents run in the background: GitHub
        # expects a fast answer, and a blocking call here would stop the
        # event loop.
        background_tasks.add_task(process_pr_background, diff_url, comments_url)
        
        return {"status": "accepted", "message": "PR review task queued."}
        
    return {"status": "ignored", "message": "Not an opened PR event."}

def process_pr_background(diff_url: str, comments_url: str):
    """Background task: fetch the diff, run the agents, post the result."""
    code_diff = requests.get(diff_url, timeout=30).text
    initial_state = {
        "messages": [],
        "code_snippet": code_diff,
        "next_agent": "supervisor",
        "final_review": ""
    }
    
    try:
        result = review_graph.invoke(initial_state, config={"callbacks": LangfuseCallbacks.handlers()})
        final_review = result.get("final_review")
        
        # Append an AI signature
        final_review += "\n\n---\n*🤖 This review was generated by the LangGraph Multi-Agent LLMOps Pipeline.*"
        
        # Post back to GitHub
        post_github_comment(comments_url, final_review)
    except Exception as e:
        print(f"Background PR processing failed: {e}")