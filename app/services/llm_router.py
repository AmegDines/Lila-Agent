"""LLM routing with Groq primary and Gemini fallback."""

from __future__ import annotations

import logging
import os
import time
from typing import TypeVar

from pydantic import BaseModel

from app.core import config
from app.services.langfuse_eval import trace_llm_generation

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_FALLBACK_MODEL = "gemini-2.5-flash"


class AIProviderUnavailable(RuntimeError):
    """Raised when every configured structured-generation provider fails."""


def _groq_result(system: str, prompt: str, schema: type[T], model: str) -> T:
    from groq import Groq

    client = Groq(api_key=config.GROQ_API_KEY)
    completion = client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": schema.__name__.lower(),
                "strict": False,
                "schema": schema.model_json_schema(),
            },
        },
        temperature=0.4,
    )
    content = completion.choices[0].message.content
    if not content:
        raise ValueError("Groq returned an empty response.")
    return schema.model_validate_json(content)


def _gemini_result(
    system: str,
    prompt: str,
    schema: type[T],
    model: str | None = None,
) -> T:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=config.GEMINI_API_KEY)
    response = client.models.generate_content(
        model=model or os.getenv("GEMINI_MODEL", GEMINI_MODEL),
        contents=f"{system}\n\n{prompt}",
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=schema,
            temperature=0.4,
        ),
    )
    if not response.text:
        raise ValueError("Gemini returned an empty response.")
    return schema.model_validate_json(response.text)


def _genai_api_error_status(exc: Exception) -> int | None:
    try:
        from google.genai.errors import APIError, ServerError
    except ImportError:
        return None
    if not isinstance(exc, (ServerError, APIError)):
        return None
    try:
        return int(exc.code)
    except (AttributeError, TypeError, ValueError):
        return None


def generate_structured(system: str, prompt: str, schema: type[T], model: str) -> T:
    """Generate and validate a Pydantic result, trying configured providers in order."""
    if not config.GROQ_API_KEY and not config.GEMINI_API_KEY:
        raise AIProviderUnavailable("AI provider is not configured. Please try again later.")

    groq_failed = False
    if config.GROQ_API_KEY:
        t0 = time.perf_counter()
        try:
            res = _groq_result(system, prompt, schema, model)
            trace_llm_generation(
                name=f"lila.{schema.__name__}",
                model=model,
                provider="groq",
                prompt_preview=prompt,
                output_preview=res.model_dump_json(),
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
            return res
        except Exception as exc:
            logger.warning("Groq request failed; trying the next configured provider: %s", exc)
            groq_failed = True
    if config.GEMINI_API_KEY:
        t0 = time.perf_counter()
        try:
            res = _gemini_result(system, prompt, schema)
            trace_llm_generation(
                name=f"lila.{schema.__name__}",
                model=os.getenv("GEMINI_MODEL", GEMINI_MODEL),
                provider="gemini",
                prompt_preview=prompt,
                output_preview=res.model_dump_json(),
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
            return res
        except Exception as exc:
            status = _genai_api_error_status(exc)
            logger.warning("Gemini request failed (status=%s): %s", status, exc)
            if status in (429, 503):
                configured_model = os.getenv("GEMINI_MODEL", GEMINI_MODEL)
                if configured_model != GEMINI_FALLBACK_MODEL:
                    fallback_started = time.perf_counter()
                    try:
                        res = _gemini_result(
                            system,
                            prompt,
                            schema,
                            model=GEMINI_FALLBACK_MODEL,
                        )
                        trace_llm_generation(
                            name=f"lila.{schema.__name__}",
                            model=GEMINI_FALLBACK_MODEL,
                            provider="gemini",
                            prompt_preview=prompt,
                            output_preview=res.model_dump_json(),
                            latency_ms=(time.perf_counter() - fallback_started) * 1000.0,
                        )
                        return res
                    except Exception as fallback_exc:
                        logger.warning(
                            "Gemini fallback model request failed: %s",
                            fallback_exc,
                        )
                if groq_failed:
                    fallback_started = time.perf_counter()
                    try:
                        res = _groq_result(system, prompt, schema, model)
                        trace_llm_generation(
                            name=f"lila.{schema.__name__}",
                            model=model,
                            provider="groq",
                            prompt_preview=prompt,
                            output_preview=res.model_dump_json(),
                            latency_ms=(time.perf_counter() - fallback_started) * 1000.0,
                        )
                        return res
                    except Exception as fallback_exc:
                        logger.warning("Groq fallback request failed: %s", fallback_exc)

    raise AIProviderUnavailable(
        "AI provider is temporarily busy. Please try again."
    )
