#!/usr/bin/env python3
"""TypeFlow — local voice typing for macOS.
Press the configured hotkey to start/stop recording. Transcript is copied to
the clipboard. Optional local LLM post-processing for tone/translation."""

import fcntl
import json
import os
import sys
import threading
import time
from enum import Enum
from pathlib import Path

# Single-instance lock — second launch exits silently.
_LOCK_PATH = Path.home() / ".typeflow.lock"
_lock_fd = open(_LOCK_PATH, "w")
try:
    fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(0)

import numpy as np
import math

import pyperclip
import rumps
import sounddevice as sd
from faster_whisper import WhisperModel
from pynput import keyboard


_LEVEL_FLOOR_DB = -60.0  # below this counts as silence


def audio_level_from_peak(peak: float) -> float:
    """Map a 0..1 audio peak to a 0..1 visual level using dBFS log scaling.

    Real mic peaks for normal speech are tiny (often 0.005-0.05). A linear
    gain doesn't make the difference between "silent" and "speaking" feel
    obvious. Mapping dBFS in [-60, 0] to [0, 1] stretches the bottom of
    the range so even quiet mics produce clearly-moving bars.
    """
    if peak <= 0.0:
        return 0.0
    db = 20.0 * math.log10(max(peak, 1e-6))
    level = (db - _LEVEL_FLOOR_DB) / (-_LEVEL_FLOOR_DB)
    return max(0.0, min(1.0, level))


SAMPLE_RATE = 16000
CHANNELS = 1
MAX_DURATION_SEC = 300
MIN_DURATION_SEC = 0.3
CONFIG_PATH = Path.home() / ".typeflow.json"
HF_CACHE = Path.home() / ".cache/huggingface/hub"

# (size, label). Default is the first one that's already cached, else "small".
MODEL_CHOICES = [
    ("scribe",         "Cloud · ElevenLabs Scribe · best for Indonesia"),
    ("small",          "Small  ·  240MB  ·  fast"),
    ("medium",         "Medium  ·  1.5GB  ·  balanced"),
    ("large-v3-turbo", "Large v3 Turbo  ·  1.5GB  ·  ChatGPT-grade"),
    ("large-v3",       "Large v3  ·  3GB  ·  max quality"),
]


def _model_repo(size: str) -> str:
    if size == "large-v3-turbo":
        return "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
    return f"Systran/faster-whisper-{size}"


def is_model_cached(size: str) -> bool:
    if size == "scribe":
        return False  # cloud engine; never "cached", never auto-default
    owner_repo = _model_repo(size).replace("/", "--")
    base = HF_CACHE / f"models--{owner_repo}"
    if not base.exists():
        return False
    for snap in (base / "snapshots").glob("*"):
        if (snap / "model.bin").exists():
            return True
    return False


class State(str, Enum):
    IDLE = "idle"
    RECORDING = "recording"
    TRANSCRIBING = "transcribing"
    POLISHING = "polishing"


def load_config():
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text())
        except Exception:
            pass
    return {}


def save_config(cfg):
    try:
        CONFIG_PATH.write_text(json.dumps(cfg))
    except Exception:
        pass


def pick_default_model() -> str:
    for size, _ in MODEL_CHOICES:
        if is_model_cached(size):
            return size
    return "small"


def list_input_devices():
    """[(index, name), ...] of devices with input channels."""
    out = []
    try:
        for i, d in enumerate(sd.query_devices()):
            if d.get("max_input_channels", 0) > 0:
                out.append((i, d["name"]))
    except Exception:
        pass
    return out


def find_device_by_name(name):
    for i, n in list_input_devices():
        if n == name:
            return i
    return None


class VoiceTypingApp(rumps.App):
    def __init__(self):
        # Use a clearly visible text title so the icon is unmistakable.
        super().__init__("TF", quit_button=None)
        cfg = load_config()
        self.language = cfg.get("language", "en")
        env_model = os.environ.get("VT_MODEL")
        self.model_size = env_model or cfg.get("model") or pick_default_model()
        self.mic_name = cfg.get("mic")  # device name or None for system default
        self.hotkey = cfg.get("hotkey", "<cmd>+\\")
        self.tone = cfg.get("tone", "off")  # "off" | "fluent" | "friendly" | "professional" | "translate_id" | "translate_en" | "custom"
        self.custom_prompt = cfg.get("custom_prompt", "")
        self._llm = None  # lazy postprocess.LocalLLM
        # Hotkey-capture state. The pynput capture listener runs on its own thread;
        # the main-thread timer reads these flags to update UI + restart the global
        # hotkey listener when capture completes.
        self._capturing_hotkey = False
        self._captured_chord = None
        self._capture_listener = None
        self.state = State.IDLE
        self.audio_chunks = []
        self.stream = None
        self.record_start = 0.0
        self.model = None
        self.model_loading = True
        self._model_lock = threading.Lock()
        self._last_notification = ""
        # Audio level state, mutated from sounddevice thread, read on main thread.
        self._current_level = 0.0
        self._bar_history = [0.0, 0.0, 0.0, 0.0, 0.0]
        self._pulse_phase = 0.0
        self._copied_until = 0.0  # show "Copied!" briefly after transcribe
        self._ready_until = 0.0   # show welcome pill briefly on first idle tick
        self._mictest_until = 0.0  # mic-test mode shows live level in idle overlay
        self._last_transcript_for_window = "Your last transcription will appear here."
        # Lazy-created UI (so NSApp is fully up when we touch AppKit).
        self._overlay = None
        self._main_window = None
        self._window_shown_once = False
        self._activation_observer = None

        self.status_item = rumps.MenuItem("Status: starting…")
        self.lang_en = rumps.MenuItem("English", callback=self._set_en)
        self.lang_id = rumps.MenuItem("Bahasa Indonesia", callback=self._set_id)
        self._sync_lang_check()

        self.model_items = {}
        for size, label in MODEL_CHOICES:
            item = rumps.MenuItem(label, callback=self._make_model_cb(size))
            self.model_items[size] = item
        self._sync_model_check()

        self.mic_menu = rumps.MenuItem("Microphone")
        # Populate the submenu BEFORE attaching to parent — once attached,
        # rumps creates the NSMenu and we can use clear()/add() afterwards.
        default_item = rumps.MenuItem("System Default", callback=self._make_mic_cb(None))
        default_item.state = self.mic_name is None
        self.mic_menu.add(default_item)
        for _, name in list_input_devices():
            it = rumps.MenuItem(name, callback=self._make_mic_cb(name))
            it.state = name == self.mic_name
            self.mic_menu.add(it)

        self.menu = [
            self.status_item,
            None,
            "Language",
            self.lang_en,
            self.lang_id,
            None,
            self.mic_menu,
            rumps.MenuItem("Test Microphone (3s)", callback=self._start_mic_test),
            None,
            "Model",
            *self.model_items.values(),
            None,
            rumps.MenuItem("Show Window", callback=self._show_window_cb),
            rumps.MenuItem("Hotkey: ⌘ + \\"),
            None,
            rumps.MenuItem("Quit", callback=rumps.quit_application),
        ]

        threading.Thread(target=self._load_model, args=(self.model_size,), daemon=True).start()

        self.hotkey_listener = None
        self._start_hotkey_listener()

        # 30 FPS for smooth overlay animation while recording.
        self._ui_timer = rumps.Timer(self._tick, 1.0 / 30.0)
        self._ui_timer.start()

    # ---------- model ----------
    def _load_model(self, size: str):
        with self._model_lock:
            self.model_loading = True
            self.model = None
            if size == "scribe":
                from cloud import ScribeSTT
                stt = ScribeSTT()
                if stt.ready:
                    self.model = stt
                    self.model_size = size
                    cfg = load_config(); cfg["model"] = size; save_config(cfg)
                else:
                    self._last_notification = "Scribe: no elevenlabs_api_key in ~/.typeflow.json"
                self.model_loading = False
                self._sync_model_check()
                return
            try:
                m = WhisperModel(size, device="auto", compute_type="auto")
                self.model = m
                self.model_size = size
                cfg = load_config()
                cfg["model"] = size
                save_config(cfg)
            except Exception as e:
                self._last_notification = f"Model load failed: {e}"
            finally:
                self.model_loading = False
                self._sync_model_check()

    def _make_model_cb(self, size: str):
        def cb(_):
            if self.model_loading or self.model_size == size:
                return
            self.model_size = size
            self._sync_model_check()
            threading.Thread(target=self._load_model, args=(size,), daemon=True).start()
        return cb

    def _sync_model_check(self):
        for size, item in self.model_items.items():
            item.state = size == self.model_size

    # ---------- microphone picker ----------
    def _rebuild_mic_menu(self):
        # Clear and rebuild — devices can change while app is running.
        self.mic_menu.clear()
        # "System Default" entry
        default_item = rumps.MenuItem(
            "System Default", callback=self._make_mic_cb(None)
        )
        default_item.state = self.mic_name is None
        self.mic_menu.add(default_item)
        for _, name in list_input_devices():
            it = rumps.MenuItem(name, callback=self._make_mic_cb(name))
            it.state = name == self.mic_name
            self.mic_menu.add(it)

    def _make_mic_cb(self, name):
        def cb(_):
            self.mic_name = name
            cfg = load_config(); cfg["mic"] = name; save_config(cfg)
            self._rebuild_mic_menu()
        return cb

    def _selected_device_index(self):
        if not self.mic_name:
            return None  # system default
        return find_device_by_name(self.mic_name)

    # ---------- mic test ----------
    def _start_mic_test(self, _):
        if self.state != State.IDLE:
            return
        # Show overlay with live peak meter for 3s using a short-lived stream.
        self._mictest_until = time.time() + 3.0

        def cb(indata, frames, time_info, status):
            peak = float(np.max(np.abs(indata.astype(np.float32))))
            new_level = audio_level_from_peak(peak)
            if new_level > self._current_level:
                self._current_level = new_level
            else:
                self._current_level = max(new_level, self._current_level * 0.82)

        def run():
            try:
                with sd.InputStream(
                    samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="float32",
                    device=self._selected_device_index(), callback=cb,
                ):
                    while time.time() < self._mictest_until:
                        time.sleep(0.05)
            except Exception as e:
                self._last_notification = f"Mic test error: {e}"
                self._mictest_until = 0.0

        threading.Thread(target=run, daemon=True).start()

    # ---------- menu callbacks ----------
    def _set_en(self, _):
        self.language = "en"
        self._sync_lang_check()
        cfg = load_config(); cfg["language"] = "en"; save_config(cfg)

    def _set_id(self, _):
        self.language = "id"
        self._sync_lang_check()
        cfg = load_config(); cfg["language"] = "id"; save_config(cfg)

    def _sync_lang_check(self):
        self.lang_en.state = self.language == "en"
        self.lang_id.state = self.language == "id"

    # ---------- hotkey ----------
    def _on_hotkey(self):
        if self.state == State.IDLE:
            self._start_recording()
        elif self.state == State.RECORDING:
            self._stop_recording()

    # ---------- recording ----------
    def _start_recording(self):
        if self.model is None:
            self._last_notification = "Model not ready yet."
            return
        self.audio_chunks = []
        self.record_start = time.time()

        def callback(indata, frames, time_info, status):
            if self.state == State.RECORDING:
                self.audio_chunks.append(indata.copy())
                peak = float(np.max(np.abs(indata.astype(np.float32))))
                new_level = audio_level_from_peak(peak)
                # Fast attack (rise immediately), slow release (held bars).
                if new_level > self._current_level:
                    self._current_level = new_level
                else:
                    self._current_level = max(new_level, self._current_level * 0.78)

        try:
            self.stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=CHANNELS,
                dtype="float32",
                device=self._selected_device_index(),
                callback=callback,
            )
            self.stream.start()
            self.state = State.RECORDING
        except Exception as e:
            self._last_notification = f"Mic error: {e}"
            self.state = State.IDLE

    def _stop_recording(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        self.state = State.TRANSCRIBING
        threading.Thread(target=self._transcribe, daemon=True).start()

    # ---------- hotkey management ----------
    def _start_hotkey_listener(self):
        if self.hotkey_listener is not None:
            try:
                self.hotkey_listener.stop()
            except Exception:
                pass
        try:
            self.hotkey_listener = keyboard.GlobalHotKeys({self.hotkey: self._on_hotkey})
            self.hotkey_listener.start()
        except Exception as e:
            self._last_notification = f"Hotkey bind failed: {e}"
            self.hotkey_listener = None

    def _hotkey_label(self) -> str:
        """Pretty version of a pynput hotkey string for the UI button."""
        s = self.hotkey
        out = (
            s.replace("<cmd>", "⌘")
             .replace("<shift>", "⇧")
             .replace("<alt>", "⌥")
             .replace("<ctrl>", "⌃")
             .replace("+", "")
        )
        return out or self.hotkey

    def _begin_hotkey_capture(self):
        """Stop the global listener and start a one-shot capture listener."""
        if self._capturing_hotkey:
            return
        self._capturing_hotkey = True
        self._captured_chord = None
        if self.hotkey_listener is not None:
            try:
                self.hotkey_listener.stop()
            except Exception:
                pass
            self.hotkey_listener = None

        pressed_mods = set()

        def name_to_mod(name: str):
            if name.startswith("cmd"):   return "<cmd>"
            if name.startswith("shift"): return "<shift>"
            if name.startswith("ctrl"):  return "<ctrl>"
            if name.startswith("alt"):   return "<alt>"
            return None

        def on_press(key):
            try:
                if isinstance(key, keyboard.Key):
                    mod = name_to_mod(key.name or "")
                    if mod:
                        pressed_mods.add(mod)
                        return None
                    if key.name == "esc":
                        # cancel
                        self._captured_chord = ""  # sentinel: cancel
                        return False
                    # Other special key — let it act as the chord trigger.
                    if pressed_mods:
                        chord = "+".join(sorted(pressed_mods)) + f"+<{key.name}>"
                        self._captured_chord = chord
                        return False
                elif isinstance(key, keyboard.KeyCode):
                    ch = key.char
                    if ch and pressed_mods:
                        chord = "+".join(sorted(pressed_mods)) + f"+{ch}"
                        self._captured_chord = chord
                        return False
            except Exception:
                self._captured_chord = ""
                return False
            return None

        self._capture_listener = keyboard.Listener(on_press=on_press)
        self._capture_listener.start()

    def _finalize_hotkey_capture(self):
        """Called from the main-thread timer once _captured_chord is set."""
        chord = self._captured_chord
        self._captured_chord = None
        self._capturing_hotkey = False
        if self._capture_listener is not None:
            try:
                self._capture_listener.stop()
            except Exception:
                pass
            self._capture_listener = None

        if chord:  # non-empty → user picked a chord
            self.hotkey = chord
            cfg = load_config(); cfg["hotkey"] = chord; save_config(cfg)
        # Always restart the listener (with whichever chord we now have).
        self._start_hotkey_listener()

    # ---------- main-window callbacks ----------
    def _ui_orb_click(self):
        # Same effect as the global hotkey.
        self._on_hotkey()

    def _ui_language_change(self, idx):
        new_lang = "en" if idx == 0 else "id"
        if new_lang == self.language:
            return
        self.language = new_lang
        self._sync_lang_check()
        cfg = load_config(); cfg["language"] = new_lang; save_config(cfg)

    def _ui_hotkey_capture(self):
        self._begin_hotkey_capture()

    def _ui_tone_change(self, key: str):
        if key == self.tone:
            return
        self.tone = key
        cfg = load_config(); cfg["tone"] = key; save_config(cfg)

    # ---------- LLM post-process ----------
    def _ensure_llm(self):
        cfg = load_config()
        want_cloud = cfg.get("postprocess") == "cloud" or self.tone == "prompt"
        if want_cloud:
            from cloud import CloudLLM
            c = CloudLLM()
            if c.ready:
                return c
        if self._llm is None:
            from postprocess import LocalLLM
            self._llm = LocalLLM()
        return self._llm

    def _polish(self, transcript: str) -> str:
        from postprocess import system_prompt_for
        prompt = system_prompt_for(self.tone, self.custom_prompt)
        if not prompt:
            return transcript
        try:
            llm = self._ensure_llm()
            return llm.rewrite(transcript, prompt)
        except Exception:
            return transcript

    # ---------- transcription ----------
    def _transcribe(self):
        try:
            if not self.audio_chunks:
                return
            audio = np.concatenate(self.audio_chunks, axis=0).flatten().astype(np.float32)
            if len(audio) < SAMPLE_RATE * MIN_DURATION_SEC:
                self._last_notification = "Too short."
                return
            if self.model_size == "scribe":
                text = self.model.transcribe(audio, language=self.language)
            else:
                segments, _info = self.model.transcribe(
                    audio,
                    language=self.language,
                    beam_size=5,
                    vad_filter=True,
                    condition_on_previous_text=False,
                )
                text = " ".join(s.text.strip() for s in segments).strip()
            if text and self.tone != "off":
                # Polish before copying. State change drives the orb UI.
                self.state = State.POLISHING
                text = self._polish(text)
            if text:
                pyperclip.copy(text)
                self._last_notification = text
                self._copied_until = time.time() + 1.6
                try:
                    rumps.notification("TypeFlow", "Copied", text[:140])
                except Exception:
                    pass
        except Exception as e:
            self._last_notification = f"Error: {e}"
        finally:
            self.state = State.IDLE

    # ---------- main-thread UI tick (30 FPS for smooth pulse) ----------
    def _tick(self, _):
        now = time.time()
        self._pulse_phase = (self._pulse_phase + 0.05) % 1.0  # cycles every ~0.66s

        # If hotkey capture produced a chord (or was cancelled with Esc), finish
        # on the main thread so we can safely (re)start the global listener.
        if self._capturing_hotkey and self._captured_chord is not None:
            self._finalize_hotkey_capture()

        if self.model_loading:
            cached = is_model_cached(self.model_size)
            verb = "Loading" if cached else "Downloading"
            self.title = "VT…"
            self.status_item.title = f"Status: {verb} {self.model_size}…"
            self._hide_overlay()
            # Show the main window even during load so the user has feedback.
            self._ensure_main_window()
            if not self._window_shown_once:
                self._main_window.show()
                self._window_shown_once = True
            self._update_main_window(
                state="loading",
                status_text=f"{verb} model…",
                hint_text=f"{self.model_size}",
                level=0.0,
                pulse=self._pulse_phase,
            )
            return

        if self.model is None:
            self.title = "⚠️"
            self.status_item.title = "Status: Model failed — see log"
            self._hide_overlay()
            self._update_main_window(
                state="loading", status_text="Model load failed",
                hint_text="See ~/.typeflow.log", level=0.0, pulse=self._pulse_phase,
            )
            return

        # Model is ready — make sure the window is open on first ready tick.
        self._ensure_main_window()
        if not self._window_shown_once:
            self._main_window.show()
            self._window_shown_once = True

        if self.state == State.RECORDING:
            elapsed_f = now - self.record_start
            elapsed = int(elapsed_f)
            self.title = f"● {elapsed // 60}:{elapsed % 60:02d}"
            self.status_item.title = f"Status: Recording  ({self.language.upper()})"
            self._push_bar(self._current_level)
            self._show_overlay(
                state="recording",
                text=f"Listening…  {elapsed // 60}:{elapsed % 60:02d}",
                level=self._current_level,
            )
            self._update_main_window(
                state="recording",
                status_text=f"Listening…  {elapsed // 60}:{elapsed % 60:02d}",
                hint_text=f"Press ⌘\\ to stop  ·  {self.language.upper()}",
                level=self._current_level, pulse=self._pulse_phase,
            )
            if elapsed >= MAX_DURATION_SEC:
                self._stop_recording()
        elif self.state == State.TRANSCRIBING:
            self.title = "…"
            self.status_item.title = "Status: Transcribing…"
            self._push_bar(0.0)
            self._show_overlay(state="transcribing", text="Transcribing…", level=0.0)
            self._update_main_window(
                state="transcribing", status_text="Transcribing…",
                hint_text=f"Model: {self.model_size}",
                level=0.0, pulse=self._pulse_phase,
            )
        elif self.state == State.POLISHING:
            self.title = "✦"
            self.status_item.title = "Status: Polishing…"
            self._push_bar(0.0)
            self._show_overlay(state="polishing", text="Polishing…", level=0.0)
            self._update_main_window(
                state="polishing", status_text="Polishing…",
                hint_text=f"Tone: {self.tone}",
                level=0.0, pulse=self._pulse_phase,
            )
        else:
            self.title = "TF"
            base = f"TypeFlow  ·  Idle  ·  {self.language.upper()}  ·  {self.model_size}"
            if self._last_notification:
                preview = self._last_notification.replace("\n", " ")[:60]
                self.status_item.title = f"{base}  •  {preview}"
            else:
                self.status_item.title = base

            if self._last_notification:
                self._last_transcript_for_window = self._last_notification

            if self._ready_until == 0.0:
                self._ready_until = now + 2.6

            if now < self._mictest_until:
                self._push_bar(self._current_level)
                self._show_overlay(
                    state="recording",
                    text=f"Mic test  ·  {int(self._current_level * 100):>3}%",
                    level=self._current_level,
                )
                self._update_main_window(
                    state="recording",
                    status_text=f"Mic test  ·  {int(self._current_level * 100)}%",
                    hint_text=self.mic_name or "System default",
                    level=self._current_level, pulse=self._pulse_phase,
                )
            elif now < self._copied_until:
                preview = (self._last_notification or "").replace("\n", " ")
                if len(preview) > 28:
                    preview = preview[:27] + "…"
                self._show_overlay(state="copied", text=f"Copied  ·  {preview}", level=0.0)
                self._update_main_window(
                    state="copied", status_text="Copied to clipboard",
                    hint_text="⌘V to paste",
                    level=0.0, pulse=self._pulse_phase,
                )
            else:
                if now < self._ready_until:
                    self._show_overlay(
                        state="idle", text="TypeFlow  ·  ⌘\\  to record", level=0.0,
                    )
                else:
                    self._hide_overlay()
                self._update_main_window(
                    state="idle", status_text="Ready",
                    hint_text=f"Press ⌘\\ to record  ·  {self.language.upper()}",
                    level=0.0, pulse=self._pulse_phase,
                )

    def _push_bar(self, value):
        self._bar_history = self._bar_history[1:] + [float(value)]

    def _ensure_overlay(self):
        if self._overlay is None:
            from overlay import Overlay
            self._overlay = Overlay()

    # ---------- main window ----------
    def _ensure_main_window(self):
        if self._main_window is None:
            from main_window import MainWindow
            self._main_window = MainWindow(
                on_orb_click=self._ui_orb_click,
                on_language_change=self._ui_language_change,
                on_hotkey_capture=self._ui_hotkey_capture,
                on_tone_change=self._ui_tone_change,
            )
            self._install_activation_observer()

    def _show_window_cb(self, _):
        self._ensure_main_window()
        self._main_window.show()

    def _install_activation_observer(self):
        # When the user clicks the Dock icon, NSApp posts didBecomeActive.
        # If the main window is hidden, re-show it.
        if self._activation_observer is not None:
            return
        from AppKit import (
            NSApplicationDidBecomeActiveNotification,
            NSNotificationCenter,
        )
        from Foundation import NSObject

        owner = self

        class _Observer(NSObject):
            def appActivated_(self_, _notif):
                try:
                    if owner._main_window is not None and not owner._main_window.visible:
                        owner._main_window.show()
                except Exception:
                    pass

        obs = _Observer.alloc().init()
        NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            obs, "appActivated:", NSApplicationDidBecomeActiveNotification, None,
        )
        self._activation_observer = obs

    def _update_main_window(self, *, state, status_text, hint_text, level, pulse):
        if self._main_window is None or not self._main_window.visible:
            return
        self._main_window.update(
            state=state, status_text=status_text, hint_text=hint_text,
            level=level, pulse=pulse,
            transcript=self._last_transcript_for_window,
            language_index=0 if self.language == "en" else 1,
            hotkey_label=self._hotkey_label(),
            capturing_hotkey=self._capturing_hotkey,
            tone_key=self.tone,
        )

    def _show_overlay(self, *, state, text, level):
        self._ensure_overlay()
        self._overlay.update(
            state=state, text=text, level=level,
            bars=list(self._bar_history), pulse=self._pulse_phase,
        )
        self._overlay.show()

    def _hide_overlay(self):
        if self._overlay is not None:
            self._overlay.hide()


if __name__ == "__main__":
    VoiceTypingApp().run()
