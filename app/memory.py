import uuid

from app.db import connection
from app.config import settings
from app.guardrails import check_evidence
from app.observability import trace


# RETRIEVE RECENT CONVERSATION HISTORY

@trace("history")
def history(tenant: str, conversation_id: uuid.UUID):

    if not tenant:
        raise ValueError("Tenant ID is required")

    max_messages = max(0, settings().memory_turns * 2)

    if max_messages == 0:
        return []

    with connection() as conn:

        rows = conn.execute(
            """
            SELECT role, content
            FROM (
                SELECT id, role, content
                FROM chat_messages
                WHERE tenant_id = %s
                  AND conversation_id = %s
                ORDER BY id DESC
                LIMIT %s
            ) recent
            ORDER BY id ASC
            """,
            (
                tenant,
                conversation_id,
                max_messages
            )
        ).fetchall()

    return [
        {
            "role": row["role"],
            "content": check_evidence(row["content"])
        }
        for row in rows
        if row["role"] in ("user", "assistant")
    ]


# SAVE USER QUESTION AND ASSISTANT RESPONSE

@trace("save_turn")
def save_turn(
    tenant: str,
    conversation_id: uuid.UUID,
    question: str,
    response: str
):

    if not tenant:
        raise ValueError("Tenant ID is required")

    if not question or not question.strip():
        raise ValueError("Question cannot be empty")

    if not response or not response.strip():
        raise ValueError("Response cannot be empty")

    # Redact recognized credentials before storing

    question = check_evidence(question)
    response = check_evidence(response)

    with connection() as conn:

        conn.execute(
            """
            INSERT INTO chat_messages (
                tenant_id,
                conversation_id,
                role,
                content
            )
            VALUES
                (%s, %s, 'user', %s),
                (%s, %s, 'assistant', %s)
            """,
            (
                tenant,
                conversation_id,
                question,
                tenant,
                conversation_id,
                response
            )
        )


# LIST CONVERSATION MESSAGES

@trace("list_messages")
def list_messages(
    tenant: str,
    conversation_id: uuid.UUID
):

    if not tenant:
        raise ValueError("Tenant ID is required")

    with connection() as conn:

        rows = conn.execute(
            """
            SELECT role, content, created_at
            FROM (
                SELECT id, role, content, created_at
                FROM chat_messages
                WHERE tenant_id = %s
                  AND conversation_id = %s
                ORDER BY id DESC
                LIMIT 100
            ) recent
            ORDER BY id ASC
            """,
            (
                tenant,
                conversation_id
            )
        ).fetchall()

    return [
        {
            "role": row["role"],
            "content": check_evidence(row["content"]),
            "created_at": row["created_at"]
        }
        for row in rows
    ]