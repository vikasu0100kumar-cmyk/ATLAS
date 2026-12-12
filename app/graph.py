from typing import TypedDict, Any

from langgraph.graph import StateGraph, START, END

from app.observability import trace
from app.aws import embed, answer
from app.vector import search
from app.config import settings

from app.guardrails import (
    check_input,
    check_output,
    check_evidence,
    BLOCKED_RESPONSE
)


# STATE DEFINITION

class State(TypedDict, total=False):

    question: str
    principal: Any
    passages: list
    answer: str
    sources: list
    status: str
    history: list


# NODE 1: INPUT GUARDRAILS

@trace("guard")
def guard(s: State):

    question = check_input(s["question"])

    # Redact recognized credentials

    question = check_evidence(question)

    return {
        "question": question
    }


# NODE 2: RETRIEVE RELEVANT DOCUMENTS

@trace("retrieve")
def retrieve(s: State):

    p = s["principal"]
    cfg = settings()

    history = s.get("history", [])

    # Include recent user question for follow-up queries

    prior_questions = [
        message["content"]
        for message in history
        if message["role"] == "user"
    ]

    if prior_questions:

        query = (
            prior_questions[-1]
            + "\nFollow-up: "
            + s["question"]
        )

    else:

        query = s["question"]

    # Sanitize query before sending it to OpenAI

    query = check_evidence(query)

    # Generate OpenAI embedding

    query_vector = embed(query)

    # Search authorized documents in Pinecone

    hits = search(
        p.tenant,
        query_vector,
        p.groups,
        p.subject
    )

    # Filter low-relevance results

    hits = [
        hit
        for hit in hits
        if hit["score"] >= cfg.min_relevance
    ]

    # Sanitize retrieved passages

    passages = []

    for hit in hits:

        metadata = dict(hit.get("metadata") or {})

        metadata["title"] = check_evidence(
            metadata.get("title", "Document")
        )

        metadata["text"] = check_evidence(
            metadata.get("text", "")
        )

        if not metadata["text"].strip():
            continue

        passages.append({
            "id": hit["id"],
            "score": hit["score"],
            "metadata": metadata
        })

    # Prepare sanitized source citations

    sources = [
        {
            "index": i + 1,

            "document_id": hit["metadata"].get(
                "document_id", ""
            ),

            "title": hit["metadata"].get(
                "title", "Document"
            ),

            "page": hit["metadata"].get(
                "page", 1
            ),

            "excerpt": hit["metadata"].get(
                "text", ""
            )[:320]
        }
        for i, hit in enumerate(passages)
    ]

    return {
        "passages": passages,
        "sources": sources
    }


# CONDITIONAL ROUTING

def route(s: State):

    if s.get("passages"):
        return "generate"

    return "no_evidence"


# NODE 3A: NO AUTHORIZED EVIDENCE

@trace("no_evidence")
def no_evidence(s: State):

    return {
        "answer": (
            "I could not find supporting evidence "
            "in documents you are authorized to access."
        ),
        "sources": [],
        "status": "no_evidence"
    }


# NODE 3B: GENERATE RESPONSE USING OPENAI

@trace("generate")
def generate(s: State):

    evidence = "\n\n".join(
        (
            f'[{i + 1}] '
            f'{hit["metadata"].get("title", "Document")}, '
            f'page {hit["metadata"].get("page", 1)}: '
            f'{hit["metadata"].get("text", "")}'
        )
        for i, hit in enumerate(s["passages"])
    )

    # Additional evidence sanitization

    evidence = check_evidence(evidence)

    # Generate response using GPT-4o-mini

    response = answer(
        question=s["question"],
        evidence=evidence,
        history=s.get("history", [])
    )

    if not response or not response.strip():

        raise ValueError(
            "OpenAI returned an empty response"
        )

    return {
        "answer": response,
        "status": "answered"
    }


# NODE 4: OUTPUT GUARDRAILS

@trace("validate")
def validate(s: State):

    response = check_output(s["answer"])

    # Block sensitive responses

    if response == BLOCKED_RESPONSE:

        return {
            "answer": response,
            "sources": [],
            "status": "blocked"
        }

    return {
        "answer": response
    }


# BUILD LANGGRAPH WORKFLOW

def make_graph():

    g = StateGraph(State)

    # Register nodes

    g.add_node("guard", guard)
    g.add_node("retrieve", retrieve)
    g.add_node("no_evidence", no_evidence)
    g.add_node("generate", generate)
    g.add_node("validate", validate)

    # Sequential edges

    g.add_edge(START, "guard")
    g.add_edge("guard", "retrieve")

    # Conditional edges

    g.add_conditional_edges(
        "retrieve",
        route,
        {
            "generate": "generate",
            "no_evidence": "no_evidence"
        }
    )

    g.add_edge("generate", "validate")
    g.add_edge("validate", END)

    g.add_edge("no_evidence", END)

    return g.compile()


# COMPILE GRAPH

graph = make_graph()


# MAIN CHAT FUNCTION

@trace("chat")
def chat(p, question, history=None):

    cfg = settings()

    history = history or []

    # One turn contains a user message
    # and an assistant message

    max_messages = max(
        0,
        cfg.memory_turns * 2
    )

    recent_history = (
        history[-max_messages:]
        if max_messages > 0
        else []
    )

    # Validate and sanitize conversation history

    safe_history = []

    for message in recent_history:

        if not isinstance(message, dict):
            continue

        role = message.get("role")

        content = message.get("content")

        if role not in ("user", "assistant"):
            continue

        if not isinstance(content, str):
            continue

        safe_history.append({
            "role": role,
            "content": check_evidence(content)[:1200]
        })

    # Execute LangGraph workflow

    result = graph.invoke({
        "principal": p,
        "question": question,
        "history": safe_history
    })

    return {
        "answer": result["answer"],
        "sources": result.get("sources", []),
        "status": result.get("status", "answered")
    }