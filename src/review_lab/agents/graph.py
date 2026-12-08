import operator
from collections.abc import Sequence
from typing import Annotated, TypedDict

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_ollama import ChatOllama
from langgraph.graph import END, StateGraph
from langgraph.prebuilt import ToolNode
from llmops_common.client.auth import GatewayAuth
from llmops_common.config.settings import settings

from review_lab.tools.analyzers import (
    analyze_performance,
    analyze_security,
    analyze_style,
)


# 1. State Definition
class AgentState(TypedDict):
    messages: Annotated[Sequence[BaseMessage], operator.add]
    code_snippet: str
    next_agent: str
    active_agent: str  # Tracks which agent is currently executing or waiting for a tool
    final_review: str
    # A model name of the gateway; default OLLAMA_DEFAULT_MODEL.
    model: str
    # Findings of bandit, pylint and the AST check, one per line. The
    # summary must agree with them.
    tool_findings: str

# 2. Tool Integration & LLM Setup
tools = [analyze_security, analyze_style, analyze_performance]
tool_node = ToolNode(tools)



class ChatModels:
    """One ChatOllama client for each model name, made on first use.

    Each LLM call stops after OLLAMA_TIMEOUT_SECONDS, so a slow model
    gives an error and does not block the request.
    """

    def __init__(self) -> None:
        self._clients: dict[str, ChatOllama] = {}

    def get(self, name: str | None) -> ChatOllama:
        name = name or settings.OLLAMA_DEFAULT_MODEL
        if name not in self._clients:
            self._clients[name] = ChatOllama(
                base_url=settings.OLLAMA_HOST,
                model=name,
                temperature=0.1,
                client_kwargs=self.client_kwargs(),
            )
        return self._clients[name]

    @staticmethod
    def client_kwargs() -> dict:
        """httpx options: the call timeout and, behind llmops-gateway, the API key."""
        options = dict(GatewayAuth.langchain_ollama_kwargs().get("client_kwargs", {}))
        options["timeout"] = settings.OLLAMA_TIMEOUT_SECONDS
        return options


chat_models = ChatModels()

# 3. Specialist Agents
def security_node(state: AgentState):
    """Specialist agent for security vulnerabilities."""
    sys_msg = SystemMessage(
        content="You are a strict Security Review Agent. Use the 'analyze_security' tool to scan the code. "
                "If you receive tool results, provide a brief and concise summary of the security findings."
    )
    tool_llm = chat_models.get(state.get("model")).bind_tools([analyze_security])
    
    messages = state["messages"]
    # If starting fresh or not returning from a tool, inject the prompt
    if not messages or (messages[-1].type != "tool" and not getattr(messages[-1], "tool_calls", None)):
         prompt = f"Analyze this code for security issues:\n\n{state['code_snippet']}"
         messages = list(messages) + [HumanMessage(content=prompt)]
         
    response = tool_llm.invoke([sys_msg] + messages)
    return {"messages": [response], "active_agent": "security_node"}

def style_node(state: AgentState):
    """Specialist agent for PEP 8 and style guidelines."""
    sys_msg = SystemMessage(
        content="You are a Python Style Agent. Use the 'analyze_style' tool to check the code. "
                "If you receive tool results, provide a brief summary of the style issues."
    )
    tool_llm = chat_models.get(state.get("model")).bind_tools([analyze_style])
    
    messages = state["messages"]
    if state.get("active_agent") != "style_node":
         prompt = f"Analyze this code for style issues:\n\n{state['code_snippet']}"
         messages = list(messages) + [HumanMessage(content=prompt)]
         
    response = tool_llm.invoke([sys_msg] + messages)
    return {"messages": [response], "active_agent": "style_node"}

def performance_node(state: AgentState):
    """Specialist agent for algorithmic complexity."""
    sys_msg = SystemMessage(
        content="You are a Performance Agent. Use the 'analyze_performance' tool to check the code. "
                "If you receive tool results, provide a brief summary of the performance bottlenecks."
    )
    tool_llm = chat_models.get(state.get("model")).bind_tools([analyze_performance])
    
    messages = state["messages"]
    if state.get("active_agent") != "performance_node":
         prompt = f"Analyze this code for performance issues:\n\n{state['code_snippet']}"
         messages = list(messages) + [HumanMessage(content=prompt)]
         
    response = tool_llm.invoke([sys_msg] + messages)
    return {"messages": [response], "active_agent": "performance_node"}

# 4. Supervisor Node (Deterministic Routing Loop)
def supervisor_node(state: AgentState):
    """
    Acts as the main router. Determines whether to execute a tool, 
    return to the calling agent, or proceed to the next phase in the pipeline.
    """
    messages = state.get("messages", [])
    if not messages:
        return {"next_agent": "security_node"}
        
    last_message = messages[-1]
    
    # Check if the LLM requested to call a tool
    if getattr(last_message, "tool_calls", None):
        return {"next_agent": "tools"}
        
    # Check if a tool just finished execution; route back to the agent that requested it
    if last_message.type == "tool":
        return {"next_agent": state.get("active_agent")}
        
    # If no tool operations are pending, proceed sequentially
    active = state.get("active_agent")
    if active == "security_node":
        return {"next_agent": "style_node"}
    elif active == "style_node":
        return {"next_agent": "performance_node"}
    elif active == "performance_node":
        return {"next_agent": "summarizer_node"}
        
    return {"next_agent": "summarizer_node"}

# 5. Summarizer Node
def summarizer_node(state: AgentState):
    """Compiles the analytical reports into a final Markdown PR comment."""
    sys_msg = SystemMessage(
        content="You are the Lead Code Reviewer. Summarize the tool findings from the previous agents "
                "into a single, highly professional GitHub PR comment."
    )
    
    # Filter only AI responses (summaries) to prevent context window overflow from raw tool outputs
    summaries = [msg.content for msg in state["messages"] if msg.type == "ai" and not getattr(msg, "tool_calls", None)]
    context = "\n\n".join(summaries)
    
    tool_findings = state.get("tool_findings") or "none"
    prompt = (
        f"Findings of the static analysis tools (these are facts):\n{tool_findings}\n\n"
        f"Here are the sub-agent summaries:\n{context}\n\n"
        "Write the final markdown PR comment. Do not contradict the tool findings; "
        "start with the most severe one."
    )
    response = chat_models.get(state.get("model")).invoke([sys_msg, HumanMessage(content=prompt)])
    
    return {"final_review": response.content, "next_agent": END}

# 6. Graph Construction
def build_review_graph():
    workflow = StateGraph(AgentState)
    
    # Register all nodes
    workflow.add_node("supervisor", supervisor_node)
    workflow.add_node("security_node", security_node)
    workflow.add_node("style_node", style_node)
    workflow.add_node("performance_node", performance_node)
    workflow.add_node("tools", tool_node)
    workflow.add_node("summarizer_node", summarizer_node)
    
    # Graph Entry
    workflow.set_entry_point("supervisor")
    
    # Supervisor conditional routing logic
    workflow.add_conditional_edges(
        "supervisor",
        lambda x: x["next_agent"],
        {
            "security_node": "security_node",
            "style_node": "style_node",
            "performance_node": "performance_node",
            "tools": "tools",
            "summarizer_node": "summarizer_node",
            END: END
        }
    )
    
    # Force all operational nodes to return to the supervisor for evaluation
    for node in ["security_node", "style_node", "performance_node", "tools"]:
        workflow.add_edge(node, "supervisor")
        
    return workflow.compile()