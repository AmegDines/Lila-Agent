import base64
import io
import logging
import os
from groq import Groq
from core.config import GROQ_API_KEY

logger = logging.getLogger(__name__)
groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None
_local_whisper_model = None


def _get_local_whisper():
    global _local_whisper_model
    if _local_whisper_model is None:
        from faster_whisper import WhisperModel
        from faster_whisper.utils import _MODELS
        from huggingface_hub import snapshot_download

        os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
        model_size = os.getenv("LOCAL_WHISPER_MODEL", "tiny.en")
        repo_id = _MODELS.get(model_size, model_size)
        local_dir = snapshot_download(repo_id, token=False)
        _local_whisper_model = WhisperModel(local_dir, device="cpu", compute_type="int8")
    return _local_whisper_model


def _transcribe_local_whisper(audio_bytes: bytes) -> str:
    model = _get_local_whisper()
    segments, _ = model.transcribe(io.BytesIO(audio_bytes), language="en", vad_filter=True)
    return " ".join(seg.text.strip() for seg in segments if seg.text).strip()


def transcribe_audio(audio_bytes: bytes, filename: str = "voice.webm") -> str:
    if not audio_bytes:
        raise ValueError("No audio was recorded. Please speak and try again.")

    groq_error = None
    if groq_client:
        try:
            transcript = groq_client.audio.transcriptions.create(
                file=(filename or "voice.webm", audio_bytes),
                model="whisper-large-v3-turbo",
                response_format="text",
                language="en",
            )
            text = getattr(transcript, "text", transcript)
            return str(text).strip()
        except Exception as exc:
            groq_error = exc
            logger.warning("Groq Whisper failed (%s); falling back to local faster-whisper.", exc)

    try:
        return _transcribe_local_whisper(audio_bytes)
    except Exception as local_exc:
        if groq_error and ("401" in str(groq_error) or "invalid_api_key" in str(groq_error).lower()):
            raise RuntimeError(
                f"Groq Whisper failed (invalid API key) and local Whisper fallback failed: {local_exc}"
            ) from local_exc
        raise RuntimeError(f"Speech transcription failed: {local_exc}") from local_exc


async def _edge_tts_async(text: str) -> bytes:
    import edge_tts

    communicate = edge_tts.Communicate(text, voice="en-US-AndrewNeural")
    chunks = bytearray()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            chunks.extend(chunk["data"])
    return bytes(chunks)


async def synthesize_speech_b64(spoken_text: str) -> tuple[str, str]:
    """Returns (base64_audio, mime_type)."""
    clean_text = (spoken_text or "Done, sir.").strip()[:420]
    if groq_client:
        try:
            resp = groq_client.audio.speech.create(
                model="canopylabs/orpheus-v1-english",
                voice="troy",
                input=clean_text,
                response_format="wav",
            )
            b64 = base64.b64encode(resp.read()).decode("utf-8")
            return b64, "audio/wav"
        except Exception as e:
            logger.warning("Groq TTS failed; falling back to Edge-TTS: %s", e)

    try:
        mp3_bytes = await _edge_tts_async(clean_text)
        if mp3_bytes:
            return base64.b64encode(mp3_bytes).decode("utf-8"), "audio/mp3"
    except Exception as exc:
        logger.warning("Edge-TTS unavailable; browser speechSynthesis fallback will be used: %s", exc)

    return "", ""
