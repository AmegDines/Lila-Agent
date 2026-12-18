"""Shared application constants."""

APP_NAME = "Lila"
APP_VERSION = "2.0.0"

DEFAULT_ESTIMATED_MINS = 45
VALID_TASK_STATUSES = ("pending", "completed")

ALLOWED_CV_EXTENSIONS = {".pdf", ".docx", ".txt", ".md"}
MAX_CV_BYTES = 10 * 1024 * 1024
MAX_AUDIO_BYTES = 25 * 1024 * 1024

TASK_PLAN_SCOPE_PROMPT = (
    "Do you want to view Today, This Week, This Month, or a specific day?"
)

INTERVIEW_LEVEL_LABELS = {
    1: "Level 1 — Foundations & Screening",
    2: "Level 2 — Applied Scenarios & Debugging",
    3: "Level 3 — Bar-Raiser & System Design",
}
