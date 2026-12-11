from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore"
    )

    # AWS S3 Configuration
    aws_region: str = "ap-southeast-2"
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    s3_bucket: str = "atlas-2026"

    # OpenAI Configuration
    openai_api_key: str = ""
    openai_embed_model: str = "text-embedding-3-small"
    openai_chat_model: str = "gpt-4o-mini"

    # Embedding Configuration
    embed_dim: int = 1024

    # PostgreSQL Configuration
    database_url: str = ""

    # Pinecone Configuration
    pinecone_api_key: str = ""
    pinecone_index_name: str = "atlas"
    pinecone_cloud: str = "aws"
    pinecone_region: str = "us-east-1"
    pinecone_ready_timeout: int = 180

    # File Upload Configuration
    max_upload_bytes: int = 10485760

    # RAG Configuration
    min_relevance: float = 0.25

    # Human-in-the-loop Configuration
    hitl_enabled: bool = True

    # Conversation Memory Configuration
    memory_turns: int = 6

    # RIUS Observability Configuration
    rius_api_key: str = ""
    rius_service_name: str = "atlas"
    rius_disabled: bool = False
    rius_capture_content: bool = False


@lru_cache
def settings() -> Settings:
    return Settings()