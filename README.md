# 🧪 Review Lab: Multi-Agent AI Code Reviewer

![Status: Completed](https://img.shields.io/badge/Status-Completed-success)
![Stack: LangGraph | FastAPI | Langfuse](https://img.shields.io/badge/Stack-LangGraph%20%7C%20FastAPI%20%7C%20Langfuse-blue)

## 📌 Problem & Objective
Traditional code review is bottlenecked by human bandwidth, while single-prompt AI reviewers often hallucinate or miss subtle architectural flaws. **Review Lab** solves this by implementing a **Multi-Agent Supervisor Pattern** (powered by LangGraph). Instead of one generic AI, the code is analyzed by specialized agents (Security, Style, Performance) grounded with actual static analysis tools (`bandit`, `pylint`, `ast`), orchestrated by a Lead Supervisor.

*Note: This architecture is a direct code-review adaptation of the Supervisor Pattern used in complex financial reasoning engines like Agentic Investing.*

## 🏗 Architecture
1. **GitHub Webhook:** Triggers on PR creation.
2. **FastAPI Background Worker:** Asynchronously processes the diff to prevent GitHub timeouts.
3. **LangGraph Orchestrator:** - **Supervisor Node:** Routes logic based on file type/state.
   - **Security Agent:** Uses `bandit` tool to find hardcoded secrets/injections.
   - **Style Agent:** Uses `pylint` tool to enforce PEP 8.
   - **Performance Agent:** Uses `ast` to detect O(N^2) complexity bottlenecks.
   - **Summarizer:** Compiles findings into a professional markdown comment.
4. **Langfuse:** Traces token usage and latency per sub-agent.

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

## 📊 Concrete Metrics (Smoke Test Baseline)
| Metric | Value | Target |
|---|---|---|
| End-to-End Review Latency | ~18.4s (Phi-3) | < 30s |
| Tool Grounding Accuracy | 100% | 100% (No Hallucinations) |
| CI/CD Pipeline Mock | 100% PASS | PASS |

## 🔌 Extension Points (Modular Design)
This lab is built to be modular. Based on specific company needs, the following components can be swapped in under 1 hour:

| Client Requirement | Target Component | Modification |
|---|---|---|
| Cloud LLM (OpenAI/Anthropic) | `llmops-common` | Switch `OLLAMA_DEFAULT_MODEL` to OpenAI via `BaseLLMClient` |
| Alternative Orchestration | `src/review_lab/agents/graph.py` | Swap LangGraph for CrewAI or AutoGen |
| Enterprise Observability | `.env` | Swap local Langfuse keys for Datadog or Arize AI |

## 🚀 Setup Instructions

```bash
cd ../../LLMOpsPlatform/llmops-platform && docker compose up -d ollama

cd ../../ReviewLab/review-lab
python -m venv .venv && source .venv/bin/activate  # .venv\Scripts\activate on Windows
pip install -e .
uvicorn review_lab.api:app --reload --port 8005
```

Or via the full stack (`docker compose up --build` from `LLMOpsPlatform/llmops-platform`), and interact through the **Review Lab** tab in the [Studio UI](../../LLMOpsUI), or as a `code_review` node in a Studio DAG.