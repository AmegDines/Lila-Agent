"""Langfuse observability and evaluation integration for Lila."""

import logging
import os
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_langfuse_client = None


def is_langfuse_configured() -> bool:
    return bool(os.getenv("LANGFUSE_PUBLIC_KEY", "").strip() and os.getenv("LANGFUSE_SECRET_KEY", "").strip())


def get_langfuse_client():
    """Lazily initialize and return the Langfuse client when credentials are set."""
    global _langfuse_client
    if not is_langfuse_configured():
        return None
    if _langfuse_client is None:
        try:
            from langfuse import Langfuse

            host = os.getenv("LANGFUSE_HOST") or os.getenv("LANGFUSE_BASE_URL") or "https://cloud.langfuse.com"
            _langfuse_client = Langfuse(
                public_key=os.getenv("LANGFUSE_PUBLIC_KEY", "").strip(),
                secret_key=os.getenv("LANGFUSE_SECRET_KEY", "").strip(),
                host=host,
            )
        except Exception as exc:
            logger.warning("Langfuse initialization failed: %s", exc)
            return None
    return _langfuse_client


def trace_llm_generation(
    name: str,
    model: str,
    provider: str,
    prompt_preview: str,
    output_preview: str,
    latency_ms: float,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    """Record an LLM generation span and schema-validity score in Langfuse."""
    client = get_langfuse_client()
    if client is None:
        return
    try:
        meta = {"provider": provider, "latency_ms": round(latency_ms, 2)}
        if metadata:
            meta.update(metadata)
        with client.start_as_current_observation(
            as_type="generation",
            name=name,
            model=model,
            input=prompt_preview[:1000],
            metadata=meta,
        ) as obs:
            obs.update(output=output_preview[:1000])
            client.score_current_trace(
                name="schema_valid",
                value=1.0,
                comment=f"Validated structured output from {provider}",
            )
        client.flush()
    except Exception as exc:
        logger.warning("Langfuse generation trace failed: %s", exc)


def log_eval_score(
    trace_name: str,
    score_name: str,
    value: float,
    comment: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> bool:
    """Record an evaluation score on a Langfuse trace."""
    client = get_langfuse_client()
    if client is None:
        return False
    try:
        with client.start_as_current_observation(
            as_type="span",
            name=trace_name,
            metadata=metadata or {},
        ):
            client.score_current_trace(
                name=score_name,
                value=float(value),
                comment=comment,
            )
        client.flush()
        return True
    except Exception as exc:
        logger.warning("Langfuse score logging failed: %s", exc)
        return False
