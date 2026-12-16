# 🧪 Review Lab: AI Code Reviewer

![Stack: FastAPI | bandit | pylint | Langfuse](https://img.shields.io/badge/Stack-FastAPI%20%7C%20bandit%20%7C%20pylint%20%7C%20Langfuse-blue)

## Problem and objective
A model alone can invent issues and line numbers. Static analyzers are exact but miss issues that need context. **Review Lab** uses both: the analyzers find issues first, then one model call writes the PR comment and adds the issues that the analyzers did not find.

## How a review works
1. `bandit` finds security issues, `pylint` finds style issues and an AST check finds nested loops (O(n²)).
2. One model call gets the code and these findings as facts. It answers in a fixed JSON shape: a markdown `summary` and its own `findings`.
3. The answer is checked. An answer outside the JSON shape gives HTTP 502, not a partial review.
4. Each finding has `severity`, `agent` (security, style or performance), `line`, `rule`, `message` and `source` (`bandit`, `pylint`, `ast` or `llm`).
5. Langfuse traces the model call when its keys are set.

The lab runs alone (`POST /review`, the UI page Review) or as the `code_review` node of an LLMOps Studio workflow. The GitHub webhook (below) uses the same review.

`POST /review` takes `code_snippet`, `model` (a model of the gateway) and `instructions` (optional). The instructions are rules of a team that go after the system prompt; they do not change the output format. The `code` gate profile of LLMOps Studio sends the prompt of the agent version as `instructions`.

## Webhook security

The webhook endpoint `/webhook/github` accepts only events that GitHub signed.

1. Make a random secret, for example with `openssl rand -hex 32`.
2. Put the secret in the webhook settings of the GitHub repository (content type `application/json`).
3. Set the same secret in `GITHUB_WEBHOOK_SECRET` for the lab.

| Condition | Result |
|---|---|
| `GITHUB_WEBHOOK_SECRET` is not set | 503. The endpoint refuses all events. |
| `X-Hub-Signature-256` is missing or wrong | 401. |
| The diff URL or the comments URL is not a GitHub HTTPS URL | 422. The lab does not send `GITHUB_TOKEN` to other hosts. |

The lab compares the HMAC-SHA256 of the raw body in constant time. The diff download and the review run in a background task, thus GitHub gets a fast response.

## 🔌 Extension Points (Modular Design)
This lab is built to be modular. Based on specific company needs, the following components can be swapped in under 1 hour:

| Client Requirement | Target Component | Modification |
|---|---|---|
| Cloud LLM (OpenAI/Anthropic) | `llmops-common` | Switch `OLLAMA_DEFAULT_MODEL` to OpenAI via `BaseLLMClient` |
| Other review prompt | `src/review_lab/review/reviewer.py` | Change `Reviewer.SYSTEM` |
| Enterprise Observability | `.env` | Swap local Langfuse keys for Datadog or Arize AI |

## Licence of the analyzers

The lab runs `pylint` as a separate process and reads its JSON output. `pylint` is licensed under GPL-2.0. The lab does not import or change it, and this repository does not contain its code. Its licence applies to the installed package, not to this repository (MIT). `bandit` is licensed under Apache-2.0.

## 🚀 Setup Instructions

```bash
cd ../../LLMOpsPlatform/llmops-platform && docker compose up -d ollama

cd ../../ReviewLab/review-lab
python -m venv .venv && source .venv/bin/activate  # .venv\Scripts\activate on Windows
pip install -e .
uvicorn review_lab.api:app --reload --port 8005
```

Or via the full stack (`docker compose up --build` from `LLMOpsPlatform/llmops-platform`), and interact through the **Review Lab** tab in the [Studio UI](../../LLMOpsUI), or as a `code_review` node in a Studio DAG.