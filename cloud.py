"""Cloud engines for TypeFlow.

- ScribeSTT: ElevenLabs Scribe speech-to-text. Dramatically better than local
  whisper-small for Bahasa Indonesia; needs network + API key.
- CloudLLM: OpenRouter chat completion for post-processing (tone/translate/
  prompt-optimizer). Used when cfg["postprocess"] == "cloud" or for presets
  that need real quality (the "prompt" preset).

Keys live in ~/.typeflow.json: elevenlabs_api_key / openrouter_api_key.
Everything fails soft: on any error the caller gets the original text back.
"""
import io, json, urllib.request, wave

import numpy as np


def _cfg():
    from pathlib import Path
    p = Path.home() / ".typeflow.json"
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def wav_bytes(audio: "np.ndarray", sample_rate: int = 16000) -> bytes:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


class ScribeSTT:
    """ElevenLabs Scribe. transcribe() mirrors the local call's output shape."""

    URL = "https://api.elevenlabs.io/v1/speech-to-text"

    def __init__(self):
        self.key = _cfg().get("elevenlabs_api_key", "")

    @property
    def ready(self):
        return bool(self.key)

    def transcribe(self, audio: "np.ndarray", language: str) -> str:
        data = wav_bytes(audio)
        boundary = "----typeflow"
        lang = {"id": "ind", "en": "eng"}.get(language, language)
        parts = []
        def field(name, value):
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
        field("model_id", "scribe_v1")
        field("language_code", lang)
        field("tag_audio_events", "false")
        parts.append(
            (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
             f"filename=\"a.wav\"\r\nContent-Type: audio/wav\r\n\r\n").encode() + data + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        body = b"".join(parts)
        req = urllib.request.Request(
            self.URL, data=body,
            headers={"xi-api-key": self.key,
                     "Content-Type": f"multipart/form-data; boundary={boundary}"})
        resp = json.load(urllib.request.urlopen(req, timeout=60))
        return (resp.get("text") or "").strip()


class CloudLLM:
    """OpenRouter chat completion; drop-in for LocalLLM.rewrite()."""

    URL = "https://openrouter.ai/api/v1/chat/completions"
    MODEL = "google/gemini-3.7-flash"

    def __init__(self):
        self.key = _cfg().get("openrouter_api_key", "")

    @property
    def ready(self):
        return bool(self.key)

    def rewrite(self, transcript: str, system_prompt: str) -> str:
        if not (transcript and system_prompt and self.key):
            return transcript
        body = json.dumps({
            "model": self.MODEL,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": transcript},
            ],
            "max_tokens": 2000,
            "reasoning": {"effort": "low"},
        }).encode()
        req = urllib.request.Request(
            self.URL, data=body,
            headers={"Authorization": "Bearer " + self.key,
                     "Content-Type": "application/json"})
        try:
            d = json.load(urllib.request.urlopen(req, timeout=45))
            out = (d["choices"][0]["message"]["content"] or "").strip()
            return out or transcript
        except Exception:
            return transcript
