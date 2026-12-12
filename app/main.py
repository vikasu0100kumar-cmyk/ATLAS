import uuid
import logging

from pathlib import Path

from fastapi import (
    FastAPI,
    Depends,
    HTTPException,
    Request
)

from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app.observability import initialize

# Initialize RIUS before importing instrumented modules
initialize()

from app.demo_context import principal, Principal
from app.aws import client
from app.config import settings
from app.db import connection, audit
from app.rag import chat

from app.guardrails import (
    classify_input,
    check_evidence,
    BLOCKED_RESPONSE
)

from app.memory import (
    history,
    save_turn,
    list_messages
)

from worker.ingest import process_s3_key


# ============================================================
# APPLICATION CONFIGURATION
# ============================================================

log = logging.getLogger(__name__)

BASE = Path(__file__).resolve().parent

app = FastAPI(
    title="Atlas Enterprise RAG",
    description="Enterprise knowledge assistant powered by OpenAI",
    docs_url="/api/docs"
)

app.mount(
    "/static",
    StaticFiles(directory=BASE / "static"),
    name="static"
)

templates = Jinja2Templates(
    directory=BASE / "templates"
)


# ============================================================
# REQUEST MODELS
# ============================================================

class Upload(BaseModel):

    filename: str = Field(
        min_length=1,
        max_length=180
    )


class Ask(BaseModel):

    question: str = Field(
        min_length=3,
        max_length=2000
    )

    conversation_id: uuid.UUID | None = None


class Feedback(BaseModel):

    document_id: str | None = None

    rating: int = Field(
        ge=-1,
        le=1
    )

    note: str = Field(
        default="",
        max_length=500
    )


class CompleteUpload(BaseModel):

    document_id: uuid.UUID


class ApprovalDecision(BaseModel):

    approve: bool


# ============================================================
# HOME PAGE
# ============================================================

@app.get("/", response_class=HTMLResponse)
def home(request: Request):

    s = settings()

    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "region": s.aws_region,
            "mode": "single-workspace demo",
            "provider": "OpenAI",
            "chat_model": s.openai_chat_model,
            "embedding_model": s.openai_embed_model
        }
    )


# ============================================================
# HEALTH CHECKS
# ============================================================

@app.get("/health/live")
def live():

    return {
        "status": "alive"
    }



@app.get("/health/ready")
def ready():

    try:

        with connection() as conn:
            conn.execute("SELECT 1").fetchone()

        return {
            "status": "ready",
            "database": "connected",
            "model_provider": "openai"
        }

    except Exception as exc:

        raise HTTPException(
            status_code=503,
            detail="Database unavailable"
        ) from exc


# ============================================================
# CREATE DOCUMENT UPLOAD
# ============================================================

@app.post("/api/documents/uploads")
def create_upload(
    body: Upload,
    p: Principal = Depends(principal)
):

    s = settings()

    filename = Path(
        body.filename.replace("\\", "/")
    ).name

    suffix = Path(filename).suffix.lower()

    if suffix not in {".pdf", ".docx", ".txt", ".md"}:

        raise HTTPException(
            status_code=400,
            detail="Allowed types: PDF, DOCX, TXT, MD"
        )

    doc_id = str(uuid.uuid4())

    key = (
        f"tenants/{p.tenant}/incoming/"
        f"{doc_id}/v1{suffix}"
    )

    # Generate temporary S3 upload URL

    url = client("s3").generate_presigned_url(
        "put_object",
        Params={
            "Bucket": s.s3_bucket,
            "Key": key,
            "ContentType": "application/octet-stream"
        },
        ExpiresIn=300
    )

    # Store document metadata in PostgreSQL

    with connection() as conn:

        conn.execute(
            """
            INSERT INTO documents (
                id,
                tenant_id,
                title,
                owner_sub,
                allowed_groups,
                s3_key,
                status,
                current_version
            )
            VALUES (
                %s, %s, %s, %s, %s, %s,
                'pending', 1
            )
            """,
            (
                doc_id,
                p.tenant,
                check_evidence(filename),
                p.subject,
                ["workspace"],
                key
            )
        )

        audit(
            conn,
            p.subject,
            p.tenant,
            "upload_requested",
            {
                "document_id": doc_id
            }
        )

    return {
        "document_id": doc_id,
        "upload_url": url,
        "headers": {
            "Content-Type": "application/octet-stream"
        }
    }


# ============================================================
# COMPLETE DOCUMENT UPLOAD AND INGESTION
# ============================================================

@app.post("/api/documents/complete")
def complete_upload(
    body: CompleteUpload,
    p: Principal = Depends(principal)
):

    # Verify tenant and document ownership

    with connection() as conn:

        row = conn.execute(
            """
            SELECT s3_key, status
            FROM documents
            WHERE id = %s
              AND tenant_id = %s
              AND (owner_sub = %s OR %s)
            """,
            (
                body.document_id,
                p.tenant,
                p.subject,
                p.admin
            )
        ).fetchone()

    if not row:

        raise HTTPException(
            status_code=404,
            detail="Document not found"
        )

    if row["status"] == "ready":

        return {
            "status": "ready"
        }

    if row["status"] == "processing":

        raise HTTPException(
            status_code=409,
            detail="Already processing"
        )

    # Trigger document ingestion

    try:

        process_s3_key(
            row["s3_key"]
        )

    except Exception as exc:

        log.exception("Document ingestion failed")

        raise HTTPException(
            status_code=502,
            detail=(
                "Ingestion failed. "
                "Check server logs and document status."
            )
        ) from exc

    # Verify actual document status after ingestion

    with connection() as conn:

        updated = conn.execute(
            """
            SELECT status
            FROM documents
            WHERE id = %s
              AND tenant_id = %s
            """,
            (
                body.document_id,
                p.tenant
            )
        ).fetchone()

    if not updated:

        raise HTTPException(
            status_code=404,
            detail="Document not found"
        )

    return {
        "document_id": str(body.document_id),
        "status": updated["status"]
    }


# ============================================================
# LIST AUTHORIZED DOCUMENTS
# ============================================================

@app.get("/api/documents")
def documents(
    p: Principal = Depends(principal)
):

    with connection() as conn:

        rows = conn.execute(
            """
            SELECT
                id,
                title,
                status,
                current_version,
                created_at,
                allowed_groups
            FROM documents
            WHERE tenant_id = %s
              AND (
                  allowed_groups && %s::text[]
                  OR owner_sub = %s
              )
            ORDER BY created_at DESC
            LIMIT 100
            """,
            (
                p.tenant,
                list(p.groups or []),
                p.subject
            )
        ).fetchall()

    return {
        "documents": rows
    }


# ============================================================
# CHAT API - OPENAI RAG
# ============================================================

@app.post("/api/chat")
def ask(
    body: Ask,
    p: Principal = Depends(principal)
):

    s = settings()

    # STEP 1: INPUT GUARDRAILS

    reason = classify_input(
        body.question
    )

    if reason:

        with connection() as conn:

            audit(
                conn,
                p.subject,
                p.tenant,
                "guardrail_input_blocked",
                {
                    "reason": reason
                }
            )

        raise HTTPException(
            status_code=400,
            detail=(
                f"Input guardrail blocked "
                f"this request ({reason})."
            )
        )

    question = check_evidence(
        body.question.strip()
    )

    conversation_id = (
        body.conversation_id
        or uuid.uuid4()
    )

    # STEP 2: HUMAN-IN-THE-LOOP APPROVAL

    approval_keywords = (
        "delete",
        "export",
        "send to",
        "update policy"
    )

    if s.hitl_enabled and any(
        keyword in question.lower()
        for keyword in approval_keywords
    ):

        with connection() as conn:

            row = conn.execute(
                """
                INSERT INTO approvals (
                    tenant_id,
                    requester,
                    question,
                    status
                )
                VALUES (%s, %s, %s, 'pending')
                RETURNING id
                """,
                (
                    p.tenant,
                    p.subject,
                    question
                )
            ).fetchone()

            audit(
                conn,
                p.subject,
                p.tenant,
                "approval_requested",
                {
                    "id": str(row["id"])
                }
            )

        return {
            "answer": (
                "This request requires administrator approval "
                "before any action. Open the Approvals tab "
                "to review it."
            ),
            "sources": [],
            "status": "pending_approval",
            "approval_id": str(row["id"]),
            "conversation_id": str(conversation_id)
        }

    # STEP 3: LOAD CONVERSATION MEMORY

    prior = history(
        p.tenant,
        conversation_id
    )

    # STEP 4: EXECUTE LANGGRAPH RAG WORKFLOW

    try:

        result = chat(
            p,
            question,
            prior
        )

    except HTTPException:

        raise

    except Exception as exc:

        log.exception("RAG workflow failed")

        raise HTTPException(
            status_code=502,
            detail="Unable to generate a response."
        ) from exc

    # STEP 5: HANDLE OUTPUT GUARDRAILS

    if (
        result.get("status") == "blocked"
        or result.get("answer") == BLOCKED_RESPONSE
    ):

        with connection() as conn:

            audit(
                conn,
                p.subject,
                p.tenant,
                "guardrail_output_blocked",
                {
                    "conversation_id": str(conversation_id)
                }
            )

        result["status"] = "guardrail_blocked"
        result["sources"] = []
        result["answer"] = BLOCKED_RESPONSE

    # STEP 6: SAVE CONVERSATION

    save_turn(
        p.tenant,
        conversation_id,
        question,
        result["answer"]
    )

    # STEP 7: RETURN FINAL RESPONSE

    return {
        **result,
        "conversation_id": str(conversation_id)
    }


# ============================================================
# CONVERSATION HISTORY
# ============================================================

@app.get("/api/conversations/{conversation_id}/messages")
def conversation_messages(
    conversation_id: uuid.UUID,
    p: Principal = Depends(principal)
):

    return {
        "conversation_id": str(conversation_id),
        "messages": list_messages(
            p.tenant,
            conversation_id
        )
    }


# ============================================================
# USER FEEDBACK
# ============================================================

@app.post("/api/feedback")
def feedback(
    body: Feedback,
    p: Principal = Depends(principal)
):

    note = check_evidence(
        body.note
    )

    with connection() as conn:

        conn.execute(
            """
            INSERT INTO feedback (
                tenant_id,
                actor,
                rating,
                note
            )
            VALUES (%s, %s, %s, %s)
            """,
            (
                p.tenant,
                p.subject,
                body.rating,
                note
            )
        )

    return {
        "saved": True
    }


# ============================================================
# ADMIN METRICS
# ============================================================

@app.get("/api/admin/metrics")
def metrics(
    p: Principal = Depends(principal)
):

    if not p.admin:

        raise HTTPException(
            status_code=403,
            detail="Admin only"
        )

    with connection() as conn:

        docs = conn.execute(
            """
            SELECT status, COUNT(*) AS total
            FROM documents
            WHERE tenant_id = %s
            GROUP BY status
            """,
            (p.tenant,)
        ).fetchall()

        fb = conn.execute(
            """
            SELECT rating, COUNT(*) AS total
            FROM feedback
            WHERE tenant_id = %s
            GROUP BY rating
            """,
            (p.tenant,)
        ).fetchall()

    return {
        "documents": docs,
        "feedback": fb
    }


# ============================================================
# LIST PENDING AND REVIEWED APPROVALS
# ============================================================

@app.get("/api/approvals")
def list_approvals(
    p: Principal = Depends(principal)
):

    if not p.admin:

        raise HTTPException(
            status_code=403,
            detail="Admin only"
        )

    with connection() as conn:

        rows = conn.execute(
            """
            SELECT
                id,
                requester,
                question,
                status,
                reviewer,
                created_at,
                reviewed_at
            FROM approvals
            WHERE tenant_id = %s
            ORDER BY created_at DESC
            LIMIT 100
            """,
            (p.tenant,)
        ).fetchall()

    return {
        "approvals": rows
    }


# ============================================================
# ADMIN APPROVAL DECISION
# ============================================================

@app.post("/api/approvals/{approval_id}/decision")
def decide(
    approval_id: uuid.UUID,
    body: ApprovalDecision,
    p: Principal = Depends(principal)
):

    if not p.admin:

        raise HTTPException(
            status_code=403,
            detail="Admin only"
        )

    decision = (
        "approved"
        if body.approve
        else "rejected"
    )

    with connection() as conn:

        row = conn.execute(
            """
            UPDATE approvals
            SET
                status = %s,
                reviewer = %s,
                reviewed_at = NOW()
            WHERE id = %s
              AND tenant_id = %s
              AND status = 'pending'
            RETURNING id
            """,
            (
                decision,
                p.subject,
                approval_id,
                p.tenant
            )
        ).fetchone()

        if not row:

            raise HTTPException(
                status_code=404,
                detail="Pending approval not found"
            )

        audit(
            conn,
            p.subject,
            p.tenant,
            "approval_decided",
            {
                "id": str(approval_id),
                "approved": body.approve
            }
        )

    # Approval records a decision only.
    # No destructive action is executed automatically.

    return {
        "status": decision,
        "executed": False
    }


# ============================================================
# GUARDRAIL METRICS
# ============================================================

@app.get("/api/admin/guardrails")
def guardrail_metrics(
    p: Principal = Depends(principal)
):

    if not p.admin:

        raise HTTPException(
            status_code=403,
            detail="Admin only"
        )

    with connection() as conn:

        rows = conn.execute(
            """
            SELECT action, COUNT(*) AS total
            FROM audit_events
            WHERE tenant_id = %s
              AND action IN (
                  'guardrail_input_blocked',
                  'guardrail_output_blocked'
              )
            GROUP BY action
            ORDER BY action
            """,
            (p.tenant,)
        ).fetchall()

    return {
        "events": rows,
        "mode": "deterministic_demo",
        "model_provider": "openai",
        "managed_bedrock_guardrails": False
    }