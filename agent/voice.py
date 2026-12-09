"""
voice.py: ElevenLabs both ways, server side only. Python standard library only.

    speak(text)          -> mp3 bytes     (text-to-speech)
    listen(audio, mime)  -> transcript    (Scribe speech-to-text, scribe_v1)
    quota()              -> characters used / limit this billing period

The API key is read here and never sent to the browser: the browser posts text or
audio to /api/speak and /api/listen on 127.0.0.1, and this module calls ElevenLabs.

Cost: the free tier gives 10,000 characters of speech a month. Spoken lines are kept
short, identical lines are served from a small in-memory cache, and anything longer
than MAX_SPEAK_CHARS is cut at a sentence boundary (the full text stays on screen).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import OrderedDict

import data

API = "https://api.elevenlabs.io/v1"
# "Daniel": premade, British, steady. Premade voices work on the free tier's API.
# Change with JARVIS_VOICE_ID in .env (e.g. IKne3meq5aSn9XLyUdCD, "Charlie", Australian).
DEFAULT_VOICE = "onwK4e9ZLuTAKqWW03F9"
TTS_MODEL = "eleven_flash_v2_5"      # fastest; the cheapest per character
STT_MODEL = "scribe_v1"
OUTPUT_FORMAT = "mp3_44100_64"
MAX_SPEAK_CHARS = 320
MAX_AUDIO_BYTES = 8 * 1024 * 1024    # ~ several minutes of opus; a turn is seconds
CACHE_ENTRIES = 40

_cache: "OrderedDict[str, bytes]" = OrderedDict()
_lock = threading.Lock()
_quota = {"at": 0.0, "value": None}


class VoiceError(Exception):
    """Raised with a message fit to show on screen."""


def api() -> str:
    return (data.secret("ELEVENLABS_BASE_URL") or API).rstrip("/")   # override only for tests


def key() -> str | None:
    return data.secret("ELEVENLABS_API_KEY")


def voice_id() -> str:
    return data.secret("JARVIS_VOICE_ID") or DEFAULT_VOICE


def ready() -> bool:
    return bool(key())


# ── text shaping ─────────────────────────────────────────────────────────────
MONTHS = "January February March April May June July August September October November December".split()


def for_speech(text: str) -> str:
    """Make a screen line sayable: no file-ish dates, symbols read properly, length capped."""
    t = text.replace("H&P", "H and P").replace("&", " and ")
    t = re.sub(r"\$(\d[\d,]*)/mo(nth)?\b", r"$\1 a month", t)
    t = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", lambda m: f"{int(m.group(3))} {MONTHS[int(m.group(2)) - 1]}", t)
    t = re.sub(r"\b(\d{4})-(\d{2})\b", lambda m: f"{MONTHS[int(m.group(2)) - 1]}", t)
    t = re.sub(r"\s+-\s+", ", ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > MAX_SPEAK_CHARS:
        cut = t[:MAX_SPEAK_CHARS]
        end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
        t = (cut[: end + 1] if end > 80 else cut.rsplit(" ", 1)[0] + "…") + " The rest is on screen."
    return t


# ── HTTP ─────────────────────────────────────────────────────────────────────
def _call(req: urllib.request.Request, timeout: int = 30) -> bytes:
    req.add_header("xi-api-key", key() or "")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            d = json.loads(e.read().decode()).get("detail")
            detail = d.get("message", "") if isinstance(d, dict) else str(d or "")
            status = d.get("status", "") if isinstance(d, dict) else ""
        except ValueError:
            status = ""
        if "unusual" in status or "unusual activity" in detail.lower():
            raise VoiceError("ElevenLabs has blocked free-tier access for this key: it saw a VPN, proxy or shared "
                             "network. Turn off any VPN and try again, or contact ElevenLabs support or upgrade.") from e
        if "quota" in status or "quota" in detail.lower():
            raise VoiceError("ElevenLabs monthly characters are used up. Voice is off until the reset; text still works.") from e
        raise VoiceError({401: "ElevenLabs key rejected", 403: "ElevenLabs key not allowed to do that",
                          429: "ElevenLabs rate limit, try again in a moment"}.get(e.code, f"ElevenLabs HTTP {e.code}")
                         + (f": {detail[:140]}" if detail else "")) from e
    except urllib.error.URLError as e:
        raise VoiceError(f"ElevenLabs unreachable ({e.reason})") from e
    except TimeoutError as e:
        raise VoiceError("ElevenLabs timed out") from e


def speak(text: str) -> bytes:
    if not ready():
        raise VoiceError("No ELEVENLABS_API_KEY in .env")
    line = for_speech(text)
    if not line:
        raise VoiceError("Nothing to say")
    ck = hashlib.sha1(f"{voice_id()}|{TTS_MODEL}|{line}".encode()).hexdigest()
    with _lock:
        if ck in _cache:
            _cache.move_to_end(ck)
            return _cache[ck]
    body = json.dumps({"text": line, "model_id": TTS_MODEL,
                       "voice_settings": {"stability": 0.5, "similarity_boost": 0.75}}).encode()
    req = urllib.request.Request(f"{api()}/text-to-speech/{voice_id()}?output_format={OUTPUT_FORMAT}",
                                 data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "audio/mpeg"})
    audio = _call(req)
    with _lock:
        _cache[ck] = audio
        while len(_cache) > CACHE_ENTRIES:
            _cache.popitem(last=False)
        _quota["at"] = 0.0          # usage changed; refresh on next read
    return audio


EXT = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "mp4", "audio/mpeg": "mp3", "audio/wav": "wav", "audio/x-wav": "wav"}


def listen(audio: bytes, mime: str) -> str:
    if not ready():
        raise VoiceError("No ELEVENLABS_API_KEY in .env")
    if not audio:
        raise VoiceError("No audio received")
    if len(audio) > MAX_AUDIO_BYTES:
        raise VoiceError("Recording too long")
    base = mime.split(";")[0].strip().lower()
    boundary = uuid.uuid4().hex
    parts = [
        (f'--{boundary}\r\nContent-Disposition: form-data; name="model_id"\r\n\r\n{STT_MODEL}\r\n').encode(),
        (f'--{boundary}\r\nContent-Disposition: form-data; name="language_code"\r\n\r\neng\r\n').encode(),
        (f'--{boundary}\r\nContent-Disposition: form-data; name="tag_audio_events"\r\n\r\nfalse\r\n').encode(),
        (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="turn.{EXT.get(base, "webm")}"\r\n'
         f"Content-Type: {base or 'application/octet-stream'}\r\n\r\n").encode() + audio + b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ]
    req = urllib.request.Request(f"{api()}/speech-to-text", data=b"".join(parts), method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    out = json.loads(_call(req, timeout=60).decode())
    return re.sub(r"\s+", " ", out.get("text", "")).strip()


def quota(max_age: float = 60.0) -> dict | None:
    """{'used': n, 'limit': n, 'tier': str} or None if the key can't read it. Free call."""
    if not ready():
        return None
    if _quota["value"] is not None and time.time() - _quota["at"] < max_age:
        return _quota["value"]
    try:
        d = json.loads(_call(urllib.request.Request(f"{api()}/user/subscription"), timeout=10).decode())
        v = {"used": d.get("character_count"), "limit": d.get("character_limit"), "tier": d.get("tier")}
    except (VoiceError, ValueError):
        v = None
    _quota.update(at=time.time(), value=v)
    return v


if __name__ == "__main__":   # python agent/voice.py "Hello Harmz"   (spends a few characters)
    import sys
    if len(sys.argv) > 1:
        mp3 = speak(" ".join(sys.argv[1:]))
        print(f"{len(mp3)} bytes of audio; transcript back: {listen(mp3, 'audio/mpeg')!r}")
    print("quota:", quota(0))
