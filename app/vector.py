import logging
import time

from functools import lru_cache
from pinecone import Pinecone, ServerlessSpec

from app.config import settings
from app.observability import trace


log = logging.getLogger(__name__)


# PINECONE INDEX INITIALIZATION

@lru_cache(maxsize=1)
def index():
    """Return an initialized Pinecone index."""

    s = settings()

    if not s.pinecone_api_key:
        raise RuntimeError("PINECONE_API_KEY is missing from .env")

    if not s.pinecone_index_name:
        raise RuntimeError("PINECONE_INDEX_NAME is missing from .env")

    pc = Pinecone(api_key=s.pinecone_api_key)

    name = s.pinecone_index_name

    # Check whether index exists
    try:
        info = pc.describe_index(name)

    except Exception as exc:

        # Only create if the index does not exist
        if getattr(exc, "status", None) != 404:
            raise

        log.info(
            "Creating Pinecone index %s (dimension=%d, metric=cosine)",
            name,
            s.embed_dim
        )

        try:
            pc.create_index(
                name=name,
                dimension=s.embed_dim,
                metric="cosine",
                spec=ServerlessSpec(
                    cloud=s.pinecone_cloud,
                    region=s.pinecone_region
                ),
                timeout=s.pinecone_ready_timeout
            )

        except Exception as create_exc:

            # Handle concurrent index creation
            if getattr(create_exc, "status", None) != 409:
                raise

        info = pc.describe_index(name)

    # Validate embedding dimension
    if int(info.dimension) != s.embed_dim:
        raise ValueError(
            f"Pinecone index {name} has dimension "
            f"{info.dimension}, expected {s.embed_dim}."
        )

    # Validate similarity metric
    if str(info.metric).lower() != "cosine":
        raise ValueError(
            f"Pinecone index {name} must use cosine metric, "
            f"got {info.metric}"
        )

    # Wait until index is ready
    deadline = time.monotonic() + s.pinecone_ready_timeout

    while not info.status["ready"]:

        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Pinecone index {name} was not ready within "
                f"{s.pinecone_ready_timeout}s"
            )

        time.sleep(3)

        info = pc.describe_index(name)

    log.info("Pinecone index %s ready", name)

    return pc.Index(host=info.host)


# TENANT NAMESPACE

def namespace(tenant):
    """Generate an isolated namespace for each tenant."""

    if not tenant:
        raise ValueError("Tenant ID is required")

    return f"tenant-{tenant}"


# STORE DOCUMENT EMBEDDINGS

@trace("upsert")
def upsert(tenant, records):
    """Store document embeddings in the tenant's namespace."""

    if not records:
        return None

    return index().upsert(
        vectors=records,
        namespace=namespace(tenant)
    )


# SEMANTIC SEARCH WITH ACCESS CONTROL

@trace("search")
def search(tenant, vector, groups, owner, limit=5):
    """Retrieve relevant documents authorized for the user."""

    s = settings()

    # Validate OpenAI embedding dimension
    if len(vector) != s.embed_dim:
        raise ValueError(
            f"Expected {s.embed_dim} dimensions, "
            f"received {len(vector)}"
        )

    if limit < 1:
        raise ValueError("Search limit must be positive")

    # Access control conditions
    conditions = []

    if groups:
        conditions.append({
            "allowed_groups": {
                "$in": list(groups)
            }
        })

    if owner:
        conditions.append({
            "owner_sub": {
                "$eq": owner
            }
        })

    # Deny retrieval when no access information is provided
    if not conditions:
        return []

    if len(conditions) == 1:
        acl = conditions[0]
    else:
        acl = {"$or": conditions}

    # Vector similarity search
    result = index().query(
        vector=vector,
        top_k=limit,
        include_metadata=True,
        namespace=namespace(tenant),
        filter=acl
    )

    return [
        {
            "id": match.id,
            "score": match.score,
            "metadata": match.metadata or {}
        }
        for match in result.matches
    ]


# DELETE DOCUMENT EMBEDDINGS

@trace("delete_document")
def delete_document(tenant, ids):
    """Delete document vectors from the tenant's namespace."""

    if ids:
        return index().delete(
            ids=ids,
            namespace=namespace(tenant)
        )

    return None