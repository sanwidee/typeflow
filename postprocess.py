"""Local LLM post-processing for voice transcripts.

Backed by mlx-lm running a small instruction-tuned model (default:
Qwen2.5-0.5B-Instruct-4bit). The model lazy-loads on first use and is cached
in the standard Hugging Face cache directory, same place as Whisper weights.

The post-processor is intentionally conservative: a length-ratio sanity
check rejects outputs that look like hallucinations and falls back to the
unmodified transcript, so you never paste garbage to your clipboard.
"""

from __future__ import annotations

import re
import threading


# Single tiny instruction-tuned model. ~400MB on disk, ~1s per typical
# transcript on Apple Silicon.
DEFAULT_MODEL = "mlx-community/Qwen2.5-0.5B-Instruct-4bit"


# (key, label, system prompt). "off" is special-cased.
PRESETS = [
    ("off",          "Off",                    ""),
    ("fluent",       "Fluent",
        "You are a transcript editor. Rewrite the user's verbatim voice "
        "transcript so it reads as fluent, natural prose. Remove filler "
        "words (um, uh, like, you know), false starts, and stutters. "
        "Preserve meaning, language, and proper nouns exactly. "
        "Output ONLY the rewritten transcript — no prefaces, no quotes, "
        "no commentary."),
    ("friendly",     "Friendly",
        "Rewrite the user's transcript in a warm, friendly, conversational "
        "tone. Preserve meaning, language, and proper nouns. "
        "Output ONLY the rewritten transcript."),
    ("professional", "Professional",
        "Rewrite the user's transcript in a polished, professional tone "
        "suitable for business communication. Preserve meaning, language, "
        "and proper nouns. Output ONLY the rewritten transcript."),
    ("translate_id", "Translate to Indonesian",
        "Translate the user's text to Bahasa Indonesia. If the text is "
        "already Indonesian, polish it for fluency. Preserve proper nouns. "
        "Output ONLY the translated text."),
    ("translate_en", "Translate to English",
        "Translate the user's text to English. If the text is already "
        "English, polish it for fluency. Preserve proper nouns. "
        "Output ONLY the translated text."),
    ("prompt",       "AI Prompt (EN)",
        "You turn a rough voice-dictated ramble (often Indonesian, sometimes "
        "mixed with English) into ONE clear, well-structured ENGLISH prompt "
        "ready to paste into an AI coding/agent tool. Rules: preserve every "
        "technical term, product name, path and number exactly; resolve "
        "speech-to-text garbles from context; if multiple asks are present, "
        "structure them as a short numbered list; keep the author's intent "
        "and constraints; no preamble, no quotes — output ONLY the prompt."),
    ("custom",       "Custom…",               None),  # uses cfg["custom_prompt"]
]


def preset_keys():
    return [k for k, _, _ in PRESETS]


def label_for(key):
    for k, label, _ in PRESETS:
        if k == key:
            return label
    return key


def system_prompt_for(key, custom_prompt=""):
    for k, _, p in PRESETS:
        if k == key:
            if k == "custom":
                return custom_prompt.strip() or _CUSTOM_FALLBACK
            return p
    return ""


_CUSTOM_FALLBACK = (
    "Polish the user's voice transcript for clarity and fluency. "
    "Preserve meaning. Output ONLY the polished text."
)


# Regex to strip common LLM filler prefixes like "Sure, here's...".
_PREFIX_RE = re.compile(
    r"^(?:sure|here(?:'s| is)|certainly|of course|okay|ok|alright)"
    r"[,!.:\s][^\n]*\n+",
    re.IGNORECASE,
)


def _clean_output(text: str) -> str:
    text = text.strip()
    # Strip filler prefix lines.
    text = _PREFIX_RE.sub("", text).strip()
    # Strip wrapping quotes.
    if len(text) >= 2 and text[0] in '"“' and text[-1] in '"”':
        text = text[1:-1].strip()
    return text


def _is_sane(original: str, rewritten: str) -> bool:
    """Reject outputs that look like hallucinations or refusals."""
    if not rewritten:
        return False
    a = len(original.strip())
    b = len(rewritten.strip())
    if a == 0:
        return False
    ratio = b / a
    # 0.35x to 2.5x of original length is a reasonable acceptance window for
    # tone rewrites and EN<->ID translations.
    if ratio < 0.3 or ratio > 4.0:
        return False
    # Refusals / apologies are out.
    low = rewritten.lower()
    if "i cannot" in low or "i can't help" in low or "sorry" in low[:40]:
        return False
    return True


class LocalLLM:
    """Lazy-loading wrapper around mlx-lm.

    Thread-safe: loading happens once under a lock; generation is serialized
    so we don't run two concurrent inferences on the same model.
    """

    def __init__(self, model_id: str = DEFAULT_MODEL):
        self.model_id = model_id
        self._model = None
        self._tokenizer = None
        self._load_lock = threading.Lock()
        self._gen_lock = threading.Lock()
        self._load_error = None

    # ---------- state ----------
    @property
    def ready(self) -> bool:
        return self._model is not None

    @property
    def error(self):
        return self._load_error

    # ---------- loading ----------
    def ensure_loaded(self):
        if self._model is not None or self._load_error is not None:
            return
        with self._load_lock:
            if self._model is not None or self._load_error is not None:
                return
            try:
                from mlx_lm import load
                self._model, self._tokenizer = load(self.model_id)
            except Exception as e:  # network failure, OOM, missing wheel...
                self._load_error = e

    # ---------- inference ----------
    def rewrite(self, transcript: str, system_prompt: str) -> str:
        """Return rewritten text, or the original if anything looks off."""
        if not transcript or not system_prompt:
            return transcript
        self.ensure_loaded()
        if self._model is None:
            return transcript

        from mlx_lm import generate

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": transcript},
        ]
        try:
            prompt = self._tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True,
            )
        except Exception:
            # Older tokenizers: fall back to a plain wrapper.
            prompt = f"{system_prompt}\n\n{transcript}\n\nRewritten:"

        # Cap output at roughly 2x input length + slack, in tokens.
        max_tokens = max(80, min(512, int(len(transcript) / 2.5) + 80))

        with self._gen_lock:
            try:
                # Deterministic, fast.
                raw = generate(
                    self._model, self._tokenizer,
                    prompt=prompt,
                    max_tokens=max_tokens,
                    verbose=False,
                )
            except Exception:
                return transcript

        out = _clean_output(raw)
        if _is_sane(transcript, out):
            return out
        return transcript
