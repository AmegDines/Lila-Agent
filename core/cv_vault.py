from pathlib import Path
from typing import List, Tuple
import logging
import os
import tempfile

import chromadb
from chromadb.utils import embedding_functions
from docx import Document
import pymupdf

from core.config import CV_STORE_DIR, CHROMA_DIR, safe_sandbox_path

logger = logging.getLogger(__name__)

_chroma_client = None
_cv_collection = None


def _build_embedding_function():
    try:
        return embedding_functions.SentenceTransformerEmbeddingFunction(
            model_name=os.getenv("EMBEDDING_MODEL_PATH", "all-MiniLM-L6-v2"),
            cache_folder=os.getenv("HF_HOME"),
        )
    except Exception as exc:
        logger.warning(
            "SentenceTransformer unavailable (%s); falling back to Chroma DefaultEmbeddingFunction.",
            exc,
        )
        return embedding_functions.DefaultEmbeddingFunction()


def _get_collection():
    global _chroma_client, _cv_collection
    if _cv_collection is None:
        _chroma_client = chromadb.PersistentClient(path=str(CHROMA_DIR))
        _cv_collection = _chroma_client.get_or_create_collection(
            name="user_cvs",
            embedding_function=_build_embedding_function(),
        )
    return _cv_collection


def extract_text(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        with pymupdf.open(str(file_path)) as doc:
            return "\n".join(page.get_text() for page in doc).strip()
    elif ext == ".docx":
        doc = Document(str(file_path))
        return "\n".join(p.text for p in doc.paragraphs).strip()
    elif ext in (".txt", ".md"):
        return file_path.read_text(encoding="utf-8", errors="ignore").strip()
    raise ValueError(f"Unsupported CV format: {ext}")


def store_cv(filename: str, file_bytes: bytes) -> str:
    if len(file_bytes) > 10 * 1024 * 1024:
        raise ValueError("CV file is too large. Maximum size is 10 MB.")
    target_path = safe_sandbox_path(filename, CV_STORE_DIR)
    if target_path.suffix.lower() not in {".pdf", ".docx", ".txt", ".md"}:
        raise ValueError("Unsupported CV format. Upload PDF, DOCX, TXT, or MD files.")
    # Parse before replacing a valid existing CV, and write atomically inside the vault.
    fd, temporary_name = tempfile.mkstemp(
        prefix=".upload-", suffix=target_path.suffix.lower(), dir=str(CV_STORE_DIR)
    )
    os.close(fd)
    temporary_path = Path(temporary_name)
    try:
        temporary_path.write_bytes(file_bytes)
        text = extract_text(temporary_path)
        if not text:
            raise ValueError("Uploaded CV contains no readable text.")
        os.replace(temporary_path, target_path)
    finally:
        temporary_path.unlink(missing_ok=True)
    _get_collection().upsert(
        ids=[target_path.name],
        documents=[text],
        metadatas=[{"filename": target_path.name}],
    )
    return text


def list_stored_cvs() -> List[str]:
    return sorted(
        f.name for f in CV_STORE_DIR.iterdir()
        if f.is_file() and not f.name.startswith(".upload-")
    )


def get_cv_text(filename: str) -> str:
    return extract_text(safe_sandbox_path(filename, CV_STORE_DIR))


def delete_cv(filename: str) -> None:
    target_path = safe_sandbox_path(filename, CV_STORE_DIR)
    if not target_path.exists():
        raise FileNotFoundError(f"CV '{filename}' not found.")
    target_path.unlink()
    try:
        _get_collection().delete(ids=[target_path.name])
    except Exception:
        pass


def match_best_cv_for_jd(jd_text: str) -> Tuple[str, str, float]:
    cvs = list_stored_cvs()
    if not cvs:
        return "", "", 0.0
    if not jd_text.strip():
        first = cvs[0]
        return first, get_cv_text(first), 100.0

    collection = _get_collection()
    indexed = set(collection.get(include=["metadatas"]).get("ids", []))
    stale = [name for name in indexed if name not in cvs]
    if stale:
        collection.delete(ids=stale)
    missing = [name for name in cvs if name not in indexed]
    for name in missing:
        collection.upsert(
            ids=[name], documents=[get_cv_text(name)], metadatas=[{"filename": name}]
        )
    results = collection.query(query_texts=[jd_text], n_results=1)
    if not results.get("ids") or not results["ids"][0]:
        first = cvs[0]
        return first, get_cv_text(first), 0.0
    best_name = results["ids"][0][0]
    best_doc = results["documents"][0][0]
    distance = results["distances"][0][0] if results.get("distances") else 0.5
    similarity_pct = round(max(0.0, min(100.0, (1.0 - distance / 2.0) * 100.0)), 1)
    return best_name, best_doc, similarity_pct
