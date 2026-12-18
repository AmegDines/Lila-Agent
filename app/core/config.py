import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(override=True)

APP_ROOT = Path(__file__).resolve().parent.parent.parent
_sandbox_setting = Path(os.getenv("SANDBOX_DIR", "sandbox_vault"))
BASE_SANDBOX = (_sandbox_setting if _sandbox_setting.is_absolute() else APP_ROOT / _sandbox_setting).resolve()
CV_STORE_DIR = (BASE_SANDBOX / "cv_store").resolve()
CHROMA_DIR = (BASE_SANDBOX / "chroma_db").resolve()
DB_PATH = (BASE_SANDBOX / "agent_state.db").resolve()
STATIC_DIR = (APP_ROOT / "static").resolve()

for d in (BASE_SANDBOX, CV_STORE_DIR, CHROMA_DIR):
    d.mkdir(parents=True, exist_ok=True)


def safe_sandbox_path(filename: str, subdir: Path = CV_STORE_DIR) -> Path:
    if not filename or "\x00" in filename:
        raise ValueError("A valid filename is required.")
    normalized = filename.replace("\\", "/")
    if "/" in normalized:
        raise PermissionError("Path components are not allowed in sandbox filenames.")
    clean_name = normalized
    if clean_name in ("", ".", "..") or ":" in clean_name:
        raise PermissionError("Invalid sandbox filename.")
    target = (subdir / clean_name).resolve()
    try:
        target.relative_to(subdir.resolve())
    except ValueError:
        raise PermissionError("Sandbox violation: Path outside mounted vault.")
    return target


GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
