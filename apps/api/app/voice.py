"""Voice transport: speech-to-text. Reuses the same agent core as chat (see main.py /v1/voice)."""
import httpx

from app.config import Settings

MAX_AUDIO_BYTES = 1_500_000  # ~ 60+ s of opus; bigger is abuse
MIN_AUDIO_BYTES = 200


class SttError(Exception):
    def __init__(self, msg: str, retryable: bool = True):
        super().__init__(msg)
        self.retryable = retryable


def stt_endpoint(s: Settings) -> tuple[str, str]:
    if s.llm_base_url_override:
        return s.llm_base_url_override.rstrip("/") + "/audio/transcriptions", "x"
    return "https://api.groq.com/openai/v1/audio/transcriptions", s.groq_api_key


async def transcribe(s: Settings, audio: bytes, mime: str = "audio/webm") -> str:
    if not MIN_AUDIO_BYTES <= len(audio) <= MAX_AUDIO_BYTES:
        raise SttError("audio too short or too long", retryable=False)
    url, key = stt_endpoint(s)
    if not key:
        raise SttError("speech-to-text is not configured", retryable=False)
    ext = "webm" if "webm" in mime else "ogg" if "ogg" in mime else "wav" if "wav" in mime else "mp4"
    try:
        async with httpx.AsyncClient(timeout=s.stt_timeout_s) as c:
            r = await c.post(url, headers={"Authorization": f"Bearer {key}"}, data={"model": s.stt_model, "language": "en"},
                             files={"file": (f"u.{ext}", audio, mime)})
    except httpx.HTTPError as e:
        raise SttError(f"stt unreachable: {type(e).__name__}") from e
    if r.status_code == 429 or r.status_code >= 500:
        raise SttError(f"stt busy ({r.status_code})")
    if r.status_code != 200:
        raise SttError(f"stt rejected audio ({r.status_code})", retryable=False)
    return (r.json().get("text") or "").strip()
