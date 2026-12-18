"""Voice engine: Groq Whisper STT, Orpheus TTS, and audio energy/VAD gating."""

from __future__ import annotations

import base64
import io
import logging
import math
import re
import struct
import wave
from typing import Any, Dict, Optional

from groq import Groq

from app.core.config import GROQ_API_KEY

logger = logging.getLogger(__name__)
groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

# Audio gate thresholds (defense in depth alongside frontend Web Audio VAD).
MIN_AUDIO_BYTES = 512
MIN_COMPRESSED_BYTES = 1024
MIN_DURATION_MS = 200
MIN_RMS = 0.004
MIN_WINDOW_RMS = 0.006
HALLUCINATION_MAX_SECONDS = 1.5

# English-only Whisper STT configuration.
WHISPER_MODEL = "whisper-large-v3"
WHISPER_LANGUAGE = "en"
WHISPER_TEMPERATURE = 0
WHISPER_PROMPT = (
    "Add today task, complete, undo, retrieve task plan, "
    "interview section, analyze, SQL, Python, FastAPI, Docker, CV."
)
WHISPER_RESPONSE_FORMAT = "text"


class NoSpeechError(ValueError):
    """Raised when an audio clip is empty, too short, silent, or unusable."""


_HALLUCINATION_PHRASES = {
    "you",
    "thank you",
    "thanks",
    "thank you very much",
    "thank you so much",
    "thanks for watching",
    "thank you for watching",
    "thank you for watching.",
    "please subscribe",
    "subscribe",
    "like and subscribe",
    "bye",
    "bye bye",
    "goodbye",
    "okay",
    "ok",
    "hmm",
    "uh",
    "um",
    "hello",
    "hi",
    "music",
    "applause",
    "silence",
    "blank audio",
    "foreign",
    "amara org",
    "subtitles by amara org",
    "transcribed by",
    "the end",
}
_HALLUCINATION_WORDS = {
    "thank", "thanks", "you", "very", "much", "so", "for", "watching",
    "please", "subscribe", "like", "and", "bye", "goodbye", "okay", "ok",
    "hmm", "uh", "um", "hello", "hi", "music", "applause", "silence",
    "blank", "audio", "foreign", "subtitles", "amara", "org", "see", "next",
    "time", "the", "end",
}


def _clean_transcript(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _normalize_phrase(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _pcm_stats(samples: list[float], sample_rate: int, channels: int) -> Dict[str, Any]:
    """Return overall RMS, loudest short-window RMS, and duration for PCM samples."""
    if not samples or sample_rate <= 0:
        return {"duration_ms": 0.0, "rms": 0.0, "max_window_rms": 0.0, "samples": 0}
    frame_count = len(samples) / max(1, channels)
    duration_ms = (frame_count / float(sample_rate)) * 1000.0
    overall_rms = math.sqrt(sum(v * v for v in samples) / len(samples))

    # 20 ms windows catch short speech inside longer silence.
    window_size = max(1, int(sample_rate * channels * 0.02))
    max_window_rms = 0.0
    for start in range(0, len(samples), window_size):
        chunk = samples[start:start + window_size]
        if not chunk:
            continue
        chunk_rms = math.sqrt(sum(v * v for v in chunk) / len(chunk))
        if chunk_rms > max_window_rms:
            max_window_rms = chunk_rms
    return {
        "duration_ms": round(duration_ms, 1),
        "rms": round(overall_rms, 6),
        "max_window_rms": round(max_window_rms, 6),
        "samples": len(samples),
    }


def _decode_pcm(raw: bytes, sample_width: int) -> list[float]:
    if not raw:
        return []
    if sample_width == 1:
        return [(b - 128) / 128.0 for b in raw]
    if sample_width == 2:
        count = len(raw) // 2
        values = struct.unpack(f"<{count}h", raw[: count * 2])
        return [v / 32768.0 for v in values]
    if sample_width == 3:
        result = []
        for i in range(0, len(raw) - 2, 3):
            value = int.from_bytes(raw[i:i + 3], "little", signed=True)
            result.append(value / 8388608.0)
        return result
    if sample_width == 4:
        count = len(raw) // 4
        values = struct.unpack(f"<{count}i", raw[: count * 4])
        return [v / 2147483648.0 for v in values]
    return []


def _analyze_wav(audio_bytes: bytes) -> Dict[str, Any]:
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wav:
            channels = wav.getnchannels()
            sample_width = wav.getsampwidth()
            sample_rate = wav.getframerate()
            frame_count = wav.getnframes()
            raw_frames = wav.readframes(frame_count)
    except Exception as exc:
        raise NoSpeechError("Audio clip could not be decoded.") from exc
    if frame_count <= 0 or not raw_frames:
        raise NoSpeechError("Audio clip contains no frames.")
    samples = _decode_pcm(raw_frames, sample_width)
    stats = _pcm_stats(samples, sample_rate, channels)
    stats.update(
        {
            "format": "wav",
            "energy_analyzed": True,
            "channels": channels,
            "sample_rate": sample_rate,
            "sample_width": sample_width,
        }
    )
    return stats


def _analyze_compressed_with_av(audio_bytes: bytes) -> Optional[Dict[str, Any]]:
    """Optionally decode compressed audio (webm/ogg/mp4) with PyAV if installed."""
    try:
        import av  # type: ignore
        import numpy as np  # type: ignore
    except Exception:
        return None
    try:
        import io as _io

        chunks = []
        sample_rate = 0
        channels = 1
        with av.open(_io.BytesIO(audio_bytes)) as container:
            streams = [stream for stream in container.streams if stream.type == "audio"]
            if not streams:
                return None
            stream = streams[0]
            sample_rate = int(stream.rate or 0)
            channels = int(stream.channels or 1)
            for frame in container.decode(stream):
                if frame.rate:
                    sample_rate = int(frame.rate)
                arr = frame.to_ndarray()
                if arr.ndim == 2:
                    arr = arr.reshape(-1)
                chunks.append(arr)
        if not chunks or not sample_rate:
            raise NoSpeechError("Audio clip contains no decodable audio.")
        joined = np.concatenate(chunks)
        dtype = str(joined.dtype)
        data = joined.astype(np.float64)
        if dtype == "int16":
            data = data / 32768.0
        elif dtype == "int32":
            data = data / 2147483648.0
        elif dtype == "uint8":
            data = (data - 128.0) / 128.0
        stats = _pcm_stats(data.tolist(), sample_rate, channels)
        stats.update(
            {
                "format": "compressed",
                "energy_analyzed": True,
                "channels": channels,
                "sample_rate": sample_rate,
            }
        )
        return stats
    except NoSpeechError:
        raise
    except Exception:
        return None


def _looks_like_audio_container(data: bytes) -> bool:
    """Recognize common audio container magic bytes for opaque fallbacks."""
    if len(data) < 4:
        return False
    if data[:4] in (b"OggS", b"RIFF", b"fLaC", b"\x1a\x45\xdf\xa3"):
        return True
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return True
    if data[:3] == b"ID3":
        return True
    if data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xfa"):
        return True
    return False


def analyze_audio(audio_bytes: bytes, filename: str = "voice.webm") -> Dict[str, Any]:
    """Inspect an uploaded clip and reject empty, too-short, or silent audio.

    Returns lightweight metadata used to gate transcription and to decide
    whether short Whisper silence hallucinations should be filtered.
    """
    if not audio_bytes:
        raise NoSpeechError("No audio was recorded. Please speak and try again.")
    data = bytes(audio_bytes)
    if len(data) < MIN_AUDIO_BYTES:
        raise NoSpeechError("Audio clip is too short. Please speak clearly and try again.")

    is_wav = data[:4] == b"RIFF" and len(data) >= 12 and data[8:12] == b"WAVE"
    if is_wav:
        stats = _analyze_wav(data)
    else:
        stats = _analyze_compressed_with_av(data)
        if stats is None:
            if len(data) < MIN_COMPRESSED_BYTES:
                raise NoSpeechError("Audio clip is too short. Please speak clearly and try again.")
            if not _looks_like_audio_container(data):
                raise NoSpeechError("Audio clip could not be decoded.")
            # Cheap silence/empty-payload guard for opaque containers.
            if len(set(data[:4096])) <= 3:
                raise NoSpeechError("No speech detected in the audio.")
            stats = {
                "format": "compressed",
                "energy_analyzed": False,
                "duration_ms": None,
                "rms": None,
                "max_window_rms": None,
            }

    duration_ms = stats.get("duration_ms")
    if duration_ms is not None and duration_ms < MIN_DURATION_MS:
        raise NoSpeechError("Audio clip is too short. Please speak clearly and try again.")
    if stats.get("energy_analyzed"):
        if float(stats.get("rms") or 0.0) < MIN_RMS and float(stats.get("max_window_rms") or 0.0) < MIN_WINDOW_RMS:
            raise NoSpeechError("No speech detected in the audio.")
        if float(stats.get("max_window_rms") or 0.0) < MIN_WINDOW_RMS:
            raise NoSpeechError("No speech detected in the audio.")
    stats["filename"] = filename or "voice.webm"
    return stats


def is_likely_hallucination(text: str, audio_info: Optional[Dict[str, Any]] = None) -> bool:
    """Detect common Whisper silence hallucinations for short/low-energy clips."""
    normalized = _normalize_phrase(text)
    if not normalized:
        return True
    info = audio_info or {}
    duration_ms = info.get("duration_ms")
    energy_known = bool(info.get("energy_analyzed"))
    rms = float(info.get("rms") or 0.0)
    peak = float(info.get("max_window_rms") or 0.0)
    low_confidence_audio = (
        not energy_known
        or duration_ms is None
        or duration_ms < HALLUCINATION_MAX_SECONDS * 1000.0
        or max(rms, peak) < 0.03
    )
    if not low_confidence_audio:
        return False
    phrases = {_normalize_phrase(p) for p in _HALLUCINATION_PHRASES}
    if normalized in phrases:
        return True
    words = normalized.split()
    if 0 < len(words) <= 14 and all(word in _HALLUCINATION_WORDS for word in words):
        return True
    return False


def filter_transcript(text: str, audio_info: Optional[Dict[str, Any]] = None) -> str:
    clean = _clean_transcript(text)
    if not clean:
        return ""
    if is_likely_hallucination(clean, audio_info):
        return ""
    return clean


def transcribe_audio(audio_bytes: bytes, filename: str = "voice.webm") -> str:
    """Transcribe audio via Groq Whisper, rejecting silent/empty/hallucinated output."""
    info = analyze_audio(audio_bytes, filename)
    if not groq_client:
        raise RuntimeError("GROQ_API_KEY is required for cloud Whisper Speech-to-Text.")
    try:
        transcript = groq_client.audio.transcriptions.create(
            file=(filename or "voice.webm", bytes(audio_bytes)),
            model=WHISPER_MODEL,
            response_format=WHISPER_RESPONSE_FORMAT,
            language=WHISPER_LANGUAGE,
            temperature=WHISPER_TEMPERATURE,
            prompt=WHISPER_PROMPT,
        )
    except Exception as exc:
        msg = str(exc)
        if "401" in msg or "invalid_api_key" in msg.lower():
            raise RuntimeError("Groq API key is invalid or expired. Update GROQ_API_KEY in .env.") from exc
        raise RuntimeError(f"Speech transcription failed: {msg}") from exc
    text = getattr(transcript, "text", transcript)
    # Log the exact raw transcript before any cleanup/routing so downstream
    # steps (and the chat bubble) never silently alter what Whisper heard.
    logger.info("STT raw transcript: %r", text)
    clean = filter_transcript(str(text), info)
    if not clean:
        raise NoSpeechError("No speech detected in the audio.")
    return clean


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
