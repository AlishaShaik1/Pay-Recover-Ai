"""Speech and future telephony interfaces for the voice attendant."""

import json
import os
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from app.modules.receivables.extraction import _groq_keys

STT_MODEL = "whisper-large-v3-turbo"
TTS_MODEL = "canopylabs/orpheus-v1-english"
MAX_AUDIO_BYTES = 2 * 1024 * 1024
FORMATS = {
    "audio/webm": ("webm", lambda data: data.startswith(b"\x1a\x45\xdf\xa3")),
    "audio/ogg": ("ogg", lambda data: data.startswith(b"OggS")),
    "audio/mp4": ("m4a", lambda data: data[4:8] == b"ftyp"),
    "audio/wav": ("wav", lambda data: data.startswith(b"RIFF") and data[8:12] == b"WAVE"),
}


class TelephonyAdapter(Protocol):
    """Contract for an approved carrier with its own signed call-status callbacks."""

    def dial(self, contact_e164: str, *, operation_id: str) -> str: ...

    def status(self, provider_call_id: str) -> str: ...

    def cancel(self, provider_call_id: str) -> None: ...


class SpeechUnavailable(Exception):
    pass


def speech_key():
    if os.getenv("VOICE_GROQ_ENABLED") != "1":
        return None
    return os.getenv("VOICE_GROQ_API_KEY") or next(iter(_groq_keys()), None)


def speech_enabled(buyer: bool):
    return bool(speech_key()) and (not buyer or os.getenv("VOICE_BUYER_AUDIO_ENABLED") == "1")


def groq_audio(path, body, content_type):
    key = speech_key()
    if not key:
        raise SpeechUnavailable("Speech is unavailable. Use text to continue.")
    request = Request("https://api.groq.com/openai/v1/audio/" + path, data=body, headers={
        "Authorization": "Bearer " + key, "Content-Type": content_type,
        "User-Agent": "PayRecoverAI/1.0 (voice integration)",
    })
    try:
        with urlopen(request, timeout=15) as response:
            result = response.read(MAX_AUDIO_BYTES + 1)
    except HTTPError as error:
        with error:
            if error.code == 400:
                try:
                    code = json.loads(error.read(4096)).get("error", {}).get("code")
                except (ValueError, AttributeError, OSError):
                    code = None
                if code == "model_terms_required":
                    raise SpeechUnavailable(
                        "A Groq organization admin must accept the speech model terms in Groq Console. "
                        "Use text to continue."
                    ) from None
        raise SpeechUnavailable(f"Groq returned HTTP {error.code}. Use text or try again.") from None
    except (URLError, TimeoutError, OSError):
        raise SpeechUnavailable("Groq speech could not be reached. Use text or try again.") from None
    if not result or len(result) > MAX_AUDIO_BYTES:
        raise SpeechUnavailable("Groq returned an unsupported speech response.")
    return result


def transcribe(data: bytes, mime_type: str):
    boundary = uuid4().hex
    extension = FORMATS[mime_type][0]
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n{STT_MODEL}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="voice.{extension}"\r\n'
        f'Content-Type: {mime_type}\r\n\r\n'
    ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
    result = groq_audio("transcriptions", body, "multipart/form-data; boundary=" + boundary)
    try:
        text = json.loads(result)["text"].strip()
    except (ValueError, KeyError, TypeError, AttributeError):
        raise SpeechUnavailable("Groq returned an unreadable transcript.") from None
    if not text:
        raise SpeechUnavailable("No speech was detected. Try again or type your message.")
    return text


def speak(text: str):
    wav = groq_audio("speech", json.dumps({
        "model": TTS_MODEL, "input": text, "voice": "troy", "response_format": "wav",
    }).encode(), "application/json")
    if not FORMATS["audio/wav"][1](wav):
        raise SpeechUnavailable("Groq returned an unreadable spoken reply.")
    return wav
