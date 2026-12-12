"""Privacy-first RIUS tracing for ATLAS."""

import logging
from functools import lru_cache

from app.config import settings

log = logging.getLogger(__name__)


# INITIALIZE RIUS

@lru_cache(maxsize=1)
def initialize():
    """Initialize RIUS once before loading instrumented modules."""

    s = settings()

    if not s.rius_api_key or s.rius_disabled:
        log.info("RIUS observability disabled")
        return False

    try:
        import rius

        rius.init(
            api_key=s.rius_api_key,
            service_name=s.rius_service_name,
            capture_content=False
        )

        log.info("RIUS observability enabled")

        return True

    except Exception:
        log.exception(
            "RIUS initialization failed. "
            "Application will continue without telemetry."
        )

        return False


# TRACING DECORATOR

def trace(name):
    """Trace sync and async functions without capturing inputs or outputs."""

    def decorate(fn):

        if not initialize():
            return fn

        try:
            import rius

            return rius.observe(
                name=name,
                capture_input=False,
                capture_output=False
            )(fn)

        except Exception:
            log.exception(
                "Failed to configure RIUS trace: %s",
                name
            )

            return fn

    return decorate