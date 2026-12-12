import io
import logging

from pathlib import Path

from docx import Document
from pypdf import PdfReader

from app.config import settings
from app.db import connection, audit
from app.observability import trace, initialize

initialize()

from app.aws import client, embed
from app.vector import upsert


# LOGGING CONFIGURATION

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

log = logging.getLogger("atlas.worker")


# SUPPORTED FILE TYPES

SUPPORTED_SUFFIXES = {
    ".pdf",
    ".docx",
    ".txt",
    ".md"
}


# DOCUMENT TEXT EXTRACTION

def parse(blob: bytes, suffix: str):

    suffix = suffix.lower()

    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError(
            f"Unsupported file type: {suffix}"
        )

    # PDF DOCUMENT

    if suffix == ".pdf":

        if not blob.startswith(b"%PDF"):
            raise ValueError("Invalid PDF document")

        reader = PdfReader(io.BytesIO(blob))

        return [
            (i + 1, page.extract_text() or "")
            for i, page in enumerate(reader.pages)
        ]

    # WORD DOCUMENT

    if suffix == ".docx":

        doc = Document(io.BytesIO(blob))

        text = "\n".join(
            paragraph.text
            for paragraph in doc.paragraphs
        )

        return [(1, text)]

    # TEXT AND MARKDOWN DOCUMENTS

    return [(1, blob.decode("utf-8"))]


# TEXT CHUNKING

def chunks(text, size=1200, overlap=180):

    if size <= 0:
        raise ValueError("Chunk size must be positive")

    if overlap < 0 or overlap >= size:
        raise ValueError(
            "Overlap must be between 0 and chunk size"
        )

    # Normalize whitespace

    text = " ".join(text.split())

    pos = 0

    while pos < len(text):

        chunk = text[pos:pos + size]

        if chunk.strip():
            yield chunk

        if pos + size >= len(text):
            break

        pos += size - overlap


# DOCUMENT INGESTION PIPELINE

@trace("process_s3_key")
def process_s3_key(key):

    s = settings()

    # STEP 1: FETCH DOCUMENT METADATA

    with connection() as conn:

        doc = conn.execute(
            """
            SELECT *
            FROM documents
            WHERE s3_key = %s
            FOR UPDATE
            """,
            (key,)
        ).fetchone()

        if not doc:

            log.warning(
                "Document not found for S3 key"
            )

            return

        if doc["status"] == "ready":

            log.info(
                "Document %s already processed",
                doc["id"]
            )

            return

        if doc["status"] not in ("pending", "failed"):
            return

        # Mark document as processing

        conn.execute(
            """
            UPDATE documents
            SET status = 'processing'
            WHERE id = %s
            """,
            (doc["id"],)
        )

    try:

        # STEP 2: VALIDATE FILE TYPE

        suffix = Path(key).suffix.lower()

        if suffix not in SUPPORTED_SUFFIXES:

            raise ValueError(
                f"Unsupported file type: {suffix}"
            )

        # STEP 3: DOWNLOAD DOCUMENT FROM AWS S3

        obj = client("s3").get_object(
            Bucket=s.s3_bucket,
            Key=key
        )

        body = obj["Body"]

        try:

            if obj["ContentLength"] > s.max_upload_bytes:

                raise ValueError("Upload too large")

            blob = body.read(
                s.max_upload_bytes + 1
            )

        finally:

            body.close()

        if len(blob) > s.max_upload_bytes:

            raise ValueError("Upload too large")

        # STEP 4: EXTRACT DOCUMENT TEXT

        pages = parse(blob, suffix)

        # Release raw document bytes

        del blob

        # STEP 5: CREATE TEXT CHUNKS

        parts = [
            (page, part)
            for page, text in pages
            for part in chunks(text)
        ]

        if not parts:

            raise ValueError(
                "No extractable text. "
                "Scanned PDFs require OCR."
            )

        log.info(
            "Document %s: extracted %d chunks",
            doc["id"],
            len(parts)
        )

        # STEP 6: GENERATE OPENAI EMBEDDINGS

        batch = []

        batch_size = 50

        for i, (page, part) in enumerate(parts):

            # Calls OpenAI through app.aws.embed()

            embedding = embed(part)

            if len(embedding) != s.embed_dim:

                raise ValueError(
                    f"Embedding dimension mismatch: "
                    f"expected {s.embed_dim}, "
                    f"received {len(embedding)}"
                )

            record = {
                "id": (
                    f'{doc["id"]}:'
                    f'{doc["current_version"]}:'
                    f'{i}'
                ),

                "values": embedding,

                "metadata": {
                    "document_id": str(doc["id"]),
                    "title": doc["title"],
                    "page": page,
                    "text": part,
                    "owner_sub": doc["owner_sub"],
                    "allowed_groups": list(
                        doc["allowed_groups"] or []
                    )
                }
            }

            batch.append(record)

            # STEP 7: STORE EMBEDDINGS IN PINECONE

            if len(batch) >= batch_size:

                upsert(
                    doc["tenant_id"],
                    batch
                )

                batch = []

        # Store remaining vectors

        if batch:

            upsert(
                doc["tenant_id"],
                batch
            )

        # STEP 8: UPDATE DOCUMENT STATUS

        with connection() as conn:

            conn.execute(
                """
                UPDATE documents
                SET status = 'ready'
                WHERE id = %s
                """,
                (doc["id"],)
            )

            # STEP 9: CREATE AUDIT RECORD

            audit(
                conn,
                doc["owner_sub"],
                doc["tenant_id"],
                "ingest_ready",
                {
                    "document_id": str(doc["id"]),
                    "chunks": len(parts)
                }
            )

        log.info(
            "Ingested document %s chunks=%d",
            doc["id"],
            len(parts)
        )

    except Exception:

        log.exception(
            "Ingestion failed for document %s",
            doc["id"]
        )

        with connection() as conn:

            conn.execute(
                """
                UPDATE documents
                SET status = 'failed'
                WHERE id = %s
                """,
                (doc["id"],)
            )

        raise