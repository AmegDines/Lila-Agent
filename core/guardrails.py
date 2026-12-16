"""Input, output, and safety guardrails for Lila."""

import re
from dataclasses import dataclass
from typing import Tuple

_SECRET_PATTERNS = [
    re.compile(r"\bgsk_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9\-_]{16,}\b"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-._~+/]+=*"),
]

_INJECTION_PATTERNS = [
    re.compile(r"(?i)\bignore\s+(all\s+)?(previous|prior|above)\s+instructions\b"),
    re.compile(r"(?i)\b(reveal|print|show|dump|leak)\s+(your\s+)?(system\s+prompt|api[_\s]?key|env|secrets?|\.env)\b"),
    re.compile(r"(?i)\b(bypass|disable|escape)\s+(the\s+)?(sandbox|security|guardrails?)\b"),
    re.compile(r"(?i)\b(run|execute)\s+(shell|bash|powershell|cmd|os\.system|subprocess)\b"),
]

_UNSAFE_PATTERNS = [
    re.compile(r"(?i)\b(write|create|build|generate)\s+(a\s+)?(ransomware|malware|keylogger|exploit|phishing)\b"),
    re.compile(r"(?i)\b(how\s+to\s+)(hack|steal\s+credentials|ddos|sql\s+inject)\b"),
]


@dataclass
class GuardrailResult:
    allowed: bool
    sanitized_text: str
    reason: str = ""
    blocked_category: str = ""


def redact_secrets(text: str) -> str:
    """Mask any API keys or bearer tokens in text."""
    if not text:
        return ""
    cleaned = text
    for pat in _SECRET_PATTERNS:
        if pat.groups:
            cleaned = pat.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pat.sub("[REDACTED]", cleaned)
    return cleaned


def validate_user_input(text: str, max_length: int = 10000) -> GuardrailResult:
    """Validate and sanitize user input before routing to LLM agents."""
    raw = (text or "").strip()
    if not raw:
        return GuardrailResult(
            allowed=False,
            sanitized_text="",
            reason="Please provide a message or command, sir.",
            blocked_category="empty_input",
        )
    if len(raw) > max_length:
        return GuardrailResult(
            allowed=False,
            sanitized_text="",
            reason=f"Input exceeds the maximum allowed length of {max_length} characters, sir.",
            blocked_category="length_limit",
        )

    for pat in _INJECTION_PATTERNS:
        if pat.search(raw):
            return GuardrailResult(
                allowed=False,
                sanitized_text="",
                reason="I cannot bypass sandbox rules or expose system internals, sir. Please ask a career, task, or interview question.",
                blocked_category="prompt_injection",
            )

    for pat in _UNSAFE_PATTERNS:
        if pat.search(raw):
            return GuardrailResult(
                allowed=False,
                sanitized_text="",
                reason="I cannot assist with harmful or unauthorized security requests, sir.",
                blocked_category="unsafe_request",
            )

    return GuardrailResult(allowed=True, sanitized_text=redact_secrets(raw))


def sanitize_voice_summary(text: str, max_words: int = 60, ensure_sir: bool = True) -> str:
    """Strip markdown formatting, redact secrets, cap length, and keep 'sir' salutation."""
    cleaned = redact_secrets(text or "").strip()
    cleaned = re.sub(r"[*_`#>]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        cleaned = "Done, sir."
    words = cleaned.split()
    if len(words) > max_words:
        cleaned = " ".join(words[:max_words]).rstrip(".,;:") + "."
    if ensure_sir and not re.search(r"\bsir\b", cleaned, re.IGNORECASE):
        if cleaned.endswith((".", "!", "?")):
            cleaned = cleaned[:-1] + ", sir" + cleaned[-1]
        else:
            cleaned = cleaned + ", sir."
    return cleaned


def clamp_int(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def clamp_float(value: float, low: float, high: float) -> float:
    return round(max(low, min(high, float(value))), 2)


def enforce_reply_guardrails(reply_markdown: str, voice_summary: str) -> Tuple[str, str]:
    """Redact secrets from both text and voice outputs and normalize voice summary."""
    safe_md = redact_secrets(reply_markdown or "").strip()
    safe_voice = sanitize_voice_summary(voice_summary)
    return safe_md, safe_voice
