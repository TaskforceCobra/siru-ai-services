"""Voice notes (F12): speech-to-text before any tool runs; spoken replies for voice turns. Sarvam AI (India).

Without SARVAM_API_KEY, STT fails the turn with a clear error and TTS returns no audio (the UI then uses the
browser's speech synthesis as a local fallback)."""
import base64
import os
import time

import httpx

SARVAM_URL = "https://api.sarvam.ai"
STT_MODEL = os.environ.get("SARVAM_STT_MODEL", "saaras:v4")
TTS_MODEL = os.environ.get("SARVAM_TTS_MODEL", "bulbul:v3")
LANG = {"ta": "ta-IN", "en": "en-IN"}


class SpeechUnavailable(RuntimeError):
    pass


def _key() -> str | None:
    return os.environ.get("SARVAM_API_KEY") or None


async def transcribe(audio_b64: str | None, mime: str | None, language: str,
                     browser_transcript: str | None = None) -> dict:
    """Sarvam when SARVAM_API_KEY is set; otherwise the transcript Chrome's Web Speech API produced in the
    browser (free, live microphone only, audio processed by Google). Either way it runs before any tool."""
    key = _key()
    if not key or not audio_b64:
        if browser_transcript and browser_transcript.strip():
            return {"text": browser_transcript.strip(), "language": LANG.get(language, "en-IN"),
                    "provider": "browser Web Speech API (fallback, no SARVAM_API_KEY)", "ms": 0}
        if not key:
            raise SpeechUnavailable("speech-to-text is not configured: set SARVAM_API_KEY in .env, or record "
                                    "live in Chrome so the browser can transcribe")
        raise SpeechUnavailable("voice turn without audio")
    audio = base64.b64decode(audio_b64)
    ext = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/wav": "wav", "audio/mpeg": "mp3",
           "audio/mp4": "m4a"}.get((mime or "").split(";")[0], "webm")
    start = time.perf_counter()
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{SARVAM_URL}/speech-to-text", headers={"api-subscription-key": key},
                         files={"file": (f"note.{ext}", audio, (mime or "audio/webm").split(";")[0])},
                         data={"model": STT_MODEL, "language_code": "unknown"})
    if r.status_code >= 400:
        raise SpeechUnavailable(f"speech-to-text failed ({r.status_code})")
    body = r.json()
    lang = (body.get("language_code") or LANG.get(language, "en-IN"))
    return {"text": body.get("transcript", "").strip(), "language": lang, "provider": f"sarvam {STT_MODEL}",
            "ms": round((time.perf_counter() - start) * 1000)}


async def synthesize(text: str, language: str) -> dict:
    start = time.perf_counter()
    key = _key()
    if not key or not text.strip():
        return {"audio_b64": None, "provider": "browser (no SARVAM_API_KEY)", "ms": 0, "mime": None}
    clean = text.strip()[:2400]
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{SARVAM_URL}/text-to-speech", headers={"api-subscription-key": key},
                         json={"text": clean, "language_code": LANG.get(language, "en-IN"), "model": TTS_MODEL,
                               "output_audio_codec": "mp3"})
    ms = round((time.perf_counter() - start) * 1000)
    if r.status_code >= 400:
        return {"audio_b64": None, "provider": f"sarvam error {r.status_code}", "ms": ms, "mime": None}
    audios = r.json().get("audios") or []
    return {"audio_b64": audios[0] if audios else None, "provider": f"sarvam {TTS_MODEL}", "ms": ms,
            "mime": "audio/mpeg"}
