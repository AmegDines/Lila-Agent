import base64
import logging
from groq import Groq
from app.core.config import GROQ_API_KEY

logger = logging.getLogger(__name__)
groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None


def transcribe_audio(audio_bytes: bytes, filename: str = "voice.webm") -> str:
    if not audio_bytes:
        raise ValueError("No audio was recorded. Please speak and try again.")
    if not groq_client:
        raise RuntimeError("GROQ_API_KEY is required for cloud Whisper Speech-to-Text.")
    try:
        transcript = groq_client.audio.transcriptions.create(
            file=(filename or "voice.webm", audio_bytes),
            model="whisper-large-v3-turbo",
            response_format="text",
            language="en",
        )
    except Exception as exc:
        msg = str(exc)
        if "401" in msg or "invalid_api_key" in msg.lower():
            raise RuntimeError("Groq API key is invalid or expired. Update GROQ_API_KEY in .env.") from exc
        raise RuntimeError(f"Speech transcription failed: {msg}") from exc
    text = getattr(transcript, "text", transcript)
    return str(text).strip()


async def synthesize_speech_b64(spoken_text: str) -> tuple[str, str]:
    """Returns (base64_audio, mime_type) via Groq Orpheus TTS, or ('', '') for browser speech fallback."""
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
            logger.warning("Groq TTS unavailable; browser speechSynthesis fallback will be used: %s", e)
    return "", ""
