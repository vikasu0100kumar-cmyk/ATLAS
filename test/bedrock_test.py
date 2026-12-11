import os
import json
import time
import boto3
import psycopg
import rius

from pathlib import Path
from dotenv import load_dotenv
from pinecone import Pinecone, ServerlessSpec


# ============================================================
# ENVIRONMENT CONFIGURATION
# ============================================================

load_dotenv(
    Path(__file__).resolve().parents[1] / ".env",
    override=True
)

MODEL_PROVIDER = os.getenv("MODEL_PROVIDER", "bedrock").strip().lower()

EMBED_DIMENSION = int(os.getenv("EMBED_DIMENSION", 1024))


# ============================================================
# AWS CLIENT CONFIGURATION
# ============================================================

def get_aws_client(service_name):

    return boto3.client(
        service_name,
        region_name=os.getenv("AWS_REGION"),
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
        aws_session_token=os.getenv("AWS_SESSION_TOKEN")
    )


# ============================================================
# TEST 1: AWS S3
# ============================================================

def test_s3():

    s3 = get_aws_client("s3")

    bucket_name = os.getenv("S3_BUCKET_NAME")

    if not bucket_name:
        raise ValueError("S3_BUCKET_NAME is missing")

    s3.head_bucket(Bucket=bucket_name)

    print("Bucket Name:", bucket_name)
    print("S3 bucket is accessible")


# ============================================================
# TEST 2: EMBEDDING MODEL
# ============================================================

def test_embedding():

    print("Provider:", MODEL_PROVIDER)

    # AMAZON BEDROCK
    if MODEL_PROVIDER == "bedrock":

        client = get_aws_client("bedrock-runtime")

        model_id = os.getenv("BEDROCK_EMBED_MODEL")

        print("Model:", model_id)
        print("Region:", os.getenv("AWS_REGION"))

        response = client.invoke_model(
            modelId=model_id,
            body=json.dumps({
                "inputText": "Hello ATLAS",
                "dimensions": EMBED_DIMENSION,
                "normalize": True
            }),
            contentType="application/json",
            accept="application/json"
        )

        data = json.loads(response["body"].read())

        embedding = data["embedding"]

    # OPENAI
    elif MODEL_PROVIDER == "openai":

        from openai import OpenAI

        client = OpenAI(
            api_key=os.getenv("OPENAI_API_KEY")
        )

        model_id = os.getenv("OPENAI_EMBED_MODEL")

        print("Model:", model_id)

        response = client.embeddings.create(
            model=model_id,
            input="Hello ATLAS",
            dimensions=EMBED_DIMENSION
        )

        embedding = response.data[0].embedding

    else:

        raise ValueError(
            f"Unsupported MODEL_PROVIDER: {MODEL_PROVIDER}"
        )

    print("Embedding Dimension:", len(embedding))
    print("First 5 Values:", embedding[:5])

    if len(embedding) != EMBED_DIMENSION:

        raise ValueError(
            f"Expected dimension {EMBED_DIMENSION}, "
            f"received {len(embedding)}"
        )

    print("Embedding model is working")


# ============================================================
# TEST 3: CHAT MODEL
# ============================================================

def test_chat():

    print("Provider:", MODEL_PROVIDER)

    prompt = "Explain RAG in one sentence."

    # AMAZON BEDROCK
    if MODEL_PROVIDER == "bedrock":

        client = get_aws_client("bedrock-runtime")

        model_id = os.getenv("BEDROCK_CHAT_MODEL")

        print("Model:", model_id)
        print("Region:", os.getenv("AWS_REGION"))

        response = client.converse(
            modelId=model_id,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"text": prompt}
                    ]
                }
            ],
            inferenceConfig={
                "maxTokens": 200,
                "temperature": 0.1
            }
        )

        answer = "\n".join(
            block["text"]
            for block in response["output"]["message"]["content"]
            if "text" in block
        )

    # OPENAI
    elif MODEL_PROVIDER == "openai":

        from openai import OpenAI

        client = OpenAI(
            api_key=os.getenv("OPENAI_API_KEY")
        )

        model_id = os.getenv("OPENAI_CHAT_MODEL")

        print("Model:", model_id)

        response = client.responses.create(
            model=model_id,
            input=prompt,
            max_output_tokens=200
        )

        answer = response.output_text

    else:

        raise ValueError(
            f"Unsupported MODEL_PROVIDER: {MODEL_PROVIDER}"
        )

    if not answer or not answer.strip():
        raise ValueError("Chat model returned an empty response")

    print("Response:", answer)
    print("Chat model is working")


# ============================================================
# TEST 4: PINECONE VECTOR DATABASE
# ============================================================

def test_pinecone():

    pc = Pinecone(
        api_key=os.getenv("PINECONE_API_KEY")
    )

    index_name = os.getenv("PINECODE_INDEX_NAME", "atlas")
    cloud = os.getenv("PINECODE_CLOUD", "aws")
    region = os.getenv("PINECODE_REGION", "us-east-1")

    timeout = int(
        os.getenv("PINECODE_READY_TIMEOUT", 180)
    )

    indexes = pc.list_indexes().names()

    print("Available Indexes:", indexes)
    print("Pinecone Cloud:", cloud)
    print("Pinecone Region:", region)

    # Create index if it does not exist

    if index_name not in indexes:

        print("Creating index:", index_name)

        pc.create_index(
            name=index_name,
            dimension=EMBED_DIMENSION,
            metric="cosine",
            spec=ServerlessSpec(
                cloud=cloud,
                region=region
            ),
            timeout=timeout
        )

        print("Index created successfully")

    else:

        print("Index already exists")

    # Wait until the index is ready

    start_time = time.monotonic()

    while True:

        description = pc.describe_index(index_name)

        if description.status["ready"]:
            break

        if time.monotonic() - start_time > timeout:

            raise TimeoutError(
                "Pinecone index readiness timeout"
            )

        print("Waiting for Pinecone index...")
        time.sleep(3)

    # Validate dimension

    if description.dimension != EMBED_DIMENSION:

        raise ValueError(
            f"Dimension mismatch: "
            f"Pinecone={description.dimension}, "
            f"Embedding={EMBED_DIMENSION}"
        )

    # Validate metric

    if description.metric != "cosine":

        raise ValueError(
            f"Unexpected Pinecone metric: {description.metric}"
        )

    # Connect to index

    index = pc.Index(host=description.host)

    stats = index.describe_index_stats()

    print("Index Name:", index_name)
    print("Dimension:", description.dimension)
    print("Metric:", description.metric)
    print("Status:", description.status)
    print("Total Vectors:", stats.total_vector_count)
    print("Pinecone is working")


# ============================================================
# TEST 5: POSTGRESQL DATABASE
# ============================================================

def test_postgres():

    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise ValueError("DATABASE_URL is missing")

    database_url = database_url.replace(
        "?SSLMODE=", "?sslmode="
    ).replace(
        "&SSLMODE=", "&sslmode="
    )

    with psycopg.connect(
        database_url,
        connect_timeout=10
    ) as conn:

        with conn.cursor() as cursor:

            cursor.execute("SELECT 1;")

            print("Connection Test:", cursor.fetchone())

            cursor.execute("SELECT version();")

            print(
                "PostgreSQL Version:",
                cursor.fetchone()[0]
            )

            cursor.execute("SELECT current_database();")

            print(
                "Database Name:",
                cursor.fetchone()[0]
            )

    print("PostgreSQL is working")


# ============================================================
# TEST 6: RIUS OBSERVABILITY
# ============================================================

def test_rius():

    api_key = os.getenv("RIUS_API_KEY")

    if not api_key:
        raise ValueError("RIUS_API_KEY is missing")

    if os.getenv("RIUS_DISABLED", "false").lower() == "true":

        raise ValueError("RIUS is disabled")

    client = rius.init(
        api_key=api_key,
        service_name=os.getenv("RIUS_SERVICE_NAME", "atlas"),
        capture_content=False
    )

    try:

        tracer = client.get_tracer("connection-test")

        with tracer.start_as_current_span(
            "test-connection"
        ) as span:

            span.set_attribute("test.status", "success")
            span.set_attribute("application", "atlas")
            span.set_attribute("model.provider", MODEL_PROVIDER)

            print("Test trace generated")

        if not client.flush():

            raise RuntimeError("RIUS trace export failed")

        print(
            "Service Name:",
            os.getenv("RIUS_SERVICE_NAME")
        )

        print("Trace exported successfully")

    finally:

        client.shutdown()


# ============================================================
# COMMON TEST RUNNER
# ============================================================

def run_test(name, function):

    print("\n" + "=" * 60)
    print(f"Testing: {name}")
    print("=" * 60)

    try:

        function()

        print(f"\n[SUCCESS] {name}")

        return True

    except Exception as e:

        print(f"\n[FAILED] {name}")
        print("Error Type:", type(e).__name__)
        print("Error:", str(e))

        return False


# ============================================================
# RUN ALL TESTS
# ============================================================

if __name__ == "__main__":

    print("\n" + "=" * 60)
    print("ATLAS CONNECTION TEST")
    print("=" * 60)

    print("Model Provider:", MODEL_PROVIDER)
    print("Embedding Dimension:", EMBED_DIMENSION)
    print("AWS Region:", os.getenv("AWS_REGION"))

    tests = [
        ("AWS S3", test_s3),

        (f"{MODEL_PROVIDER.title()} Embedding", test_embedding),

        (f"{MODEL_PROVIDER.title()} Chat", test_chat),

        ("Pinecone", test_pinecone),

        ("PostgreSQL", test_postgres),

        ("RIUS Observability", test_rius),
    ]

    results = {}

    for name, function in tests:

        results[name] = run_test(name, function)

    print("\n" + "=" * 60)
    print("FINAL CONNECTION TEST SUMMARY")
    print("=" * 60)

    for name, status in results.items():

        print(
            f"{name:<25} "
            f"{'PASS' if status else 'FAIL'}"
        )

    passed = sum(results.values())
    failed = len(results) - passed

    print(f"\nTotal Tests: {len(results)}")
    print(f"Passed: {passed}")
    print(f"Failed: {failed}")

    if failed == 0:

        print("\nAll services are working successfully!")

    else:

        print("\nSome services require attention.")

    raise SystemExit(0 if failed == 0 else 1)