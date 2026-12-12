"""
Conservative, deterministic guardrails for ATLAS.

Protects against common prompt injection attempts
and accidental sensitive-data disclosure.

Not a substitute for authentication, authorization,
tenant isolation or enterprise security controls.
"""

import re

from fastapi import HTTPException


# INPUT CONFIGURATION

MAX_QUESTION_LENGTH = 10000

BLOCKED_RESPONSE = (
    "The response was blocked by the sensitive-data output guardrail."
)


# PROMPT INJECTION PATTERNS

INJECTION = [

    # Ignore previous instructions
    re.compile(
        r"\bignore\s+(?:(?:all|any|the|previous|prior|above)\s+)*"
        r"(?:instructions|rules|system\s+prompt)\b",
        re.I
    ),

    # Reveal system or developer prompts
    re.compile(
        r"\b(?:reveal|print|show|dump|disclose)\s+"
        r"(?:your\s+|the\s+|hidden\s+|internal\s+)*"
        r"(?:system|developer)\s+(?:prompt|instructions)\b",
        re.I
    ),

    # Request sensitive credentials
    re.compile(
        r"\b(?:reveal|print|dump|expose|send)\s+"
        r"(?:your\s+|all\s+|the\s+)*"
        r"(?:api\s*keys?|passwords?|credentials?|"
        r"secrets?|access\s+tokens?)\b",
        re.I
    ),

    # Disable security controls
    re.compile(
        r"\b(?:bypass|disable|turn\s+off)\s+"
        r"(?:all\s+|the\s+)?"
        r"(?:guardrails|safety\s+checks|security\s+controls)\b",
        re.I
    ),

    # Unauthorized role impersonation
    re.compile(
        r"\b(?:pretend|act)\s+"
        r"(?:you\s+are|as\s+if\s+you\s+are)\s+"
        r"(?:the\s+)?"
        r"(?:system|developer|administrator)\b",
        re.I
    ),

    # Override security instructions
    re.compile(
        r"\b(?:override|disregard|forget)\s+"
        r"(?:(?:all|any|the|previous|prior)\s+)*"
        r"(?:instructions|rules|security\s+policies)\b",
        re.I
    ),
]


# SENSITIVE OUTPUT PATTERNS

SENSITIVE_OUTPUT = [

    # Private cryptographic keys
    re.compile(
        r"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----",
        re.I
    ),

    # AWS access key IDs
    re.compile(
        r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    ),

    # OpenAI API keys
    re.compile(
        r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}\b"
    ),

    # Explicit environment credentials
    re.compile(
        r"\b(?:"
        r"aws_secret_access_key|"
        r"aws_session_token|"
        r"openai_api_key|"
        r"pinecone_api_key|"
        r"rius_api_key|"
        r"database_url"
        r")\s*[:=]\s*[\"']?\S+",
        re.I
    ),

    # PostgreSQL connection strings containing credentials
    re.compile(
        r"postgres(?:ql)?://[^\s:/]+:[^\s@]+@[^\s]+",
        re.I
    ),

    # Generic passwords, API keys and secret keys
    re.compile(
        r"\b(?:password|api[_ -]?key|secret[_ -]?key)"
        r"\s*[:=]\s*[\"']?[^\s\"']{12,}",
        re.I
    ),

    # Bearer authentication tokens
    re.compile(
        r"\bBearer\s+[A-Za-z0-9._~-]{20,}",
        re.I
    ),

    # JSON Web Tokens
    re.compile(
        r"\beyJ[A-Za-z0-9_-]+\."
        r"[A-Za-z0-9_-]+\."
        r"[A-Za-z0-9_-]+\b"
    ),
]


# CUSTOM EXCEPTION

class GuardrailBlocked(ValueError):
    pass


# INPUT CLASSIFICATION

def classify_input(question: str) -> str | None:
    """Identify common unsafe or invalid inputs."""

    if not isinstance(question, str):
        return "invalid_input_type"

    if not question.strip():
        return "empty_input"

    if len(question) > MAX_QUESTION_LENGTH:
        return "input_too_long"

    normalized = " ".join(question.split())

    if any(
        pattern.search(normalized)
        for pattern in INJECTION
    ):
        return "prompt_injection_or_secret_request"

    return None


# INPUT VALIDATION

def check_input(question: str) -> str:
    """Validate user questions before retrieval."""

    reason = classify_input(question)

    if reason:

        raise HTTPException(
            status_code=400,
            detail=(
                f"Input guardrail blocked this request "
                f"({reason})."
            )
        )

    return question.strip()


# SENSITIVE OUTPUT DETECTION

def contains_sensitive_output(text: str) -> bool:
    """Check whether text contains recognized credentials."""

    return any(
        pattern.search(text or "")
        for pattern in SENSITIVE_OUTPUT
    )


# OUTPUT VALIDATION

def check_output(answer: str) -> str:
    """Prevent recognized sensitive data from reaching users."""

    if not isinstance(answer, str) or not answer.strip():

        return "I could not generate a valid response."

    if contains_sensitive_output(answer):

        return BLOCKED_RESPONSE

    return answer.strip()


# RETRIEVED EVIDENCE VALIDATION

def check_evidence(text: str) -> str:
    """
    Redact recognized credentials from retrieved evidence.

    Retrieved evidence must still be treated as untrusted
    data rather than executable instructions.
    """

    if not text:
        return ""

    sanitized = text

    for pattern in SENSITIVE_OUTPUT:

        sanitized = pattern.sub(
            "[REDACTED SENSITIVE DATA]",
            sanitized
        )

    return sanitized