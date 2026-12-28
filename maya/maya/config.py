"""Reads config.toml. A missing setting gets the default below."""
import os
import tomllib
from types import SimpleNamespace

from .errors import RobotError

FOLDER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.expanduser("~/Maya")          # photos, memory and saved speech

DEFAULTS = {
    "name": "Maya", "wake_words": ["maya"], "hands_free": True, "chat_window": 25,
    "features": ["camera", "games", "companion"], "sleep_after": 60,
    "personality": "You are a small, friendly robot girl. Answer in one to three short sentences.",
    "brain": {"provider": "local"},
    "local": {"url": "http://192.168.1.100:8100/v1", "api_key": "", "chat_model": "qwen3.5:9b",
              "thinking": False,
              "vision_model": "qwen3.5:9b", "speech_to_text_url": "", "text_to_speech_url": "",
              "speech_to_text_model": "whisper-1", "text_to_speech_model": "tts-1",
              "voice": "default"},
    "gemini": {"chat_model": "gemini-3.5-flash-lite", "voice_model": "gemini-3.8-flash-lite-tts",
               "voice": "Leda"},
    "audio": {"volume": 0.7, "speech_above_noise": 10, "end_silence": 0.7},
    "screen": {"spi_hz": 32_000_000, "spi_mode": 3, "invert_colours": True, "fps": 30},
    "camera": {"rotate": 0, "countdown": True},
}


def load(path=None):
    path = path or os.path.join(FOLDER, "config.toml")
    try:
        with open(path, "rb") as f:
            given = tomllib.load(f)
    except FileNotFoundError:
        given = {}
    except tomllib.TOMLDecodeError as error:
        raise RobotError(f"config.toml has a typing mistake: {error}") from None

    settings = {}
    for key, default in DEFAULTS.items():
        value = given.get(key, default)
        if isinstance(default, dict):
            if not isinstance(value, dict):
                raise RobotError(f"config.toml: [{key}] must be a section.")
            settings[key] = SimpleNamespace(**{**default, **value})
        else:
            settings[key] = value
    # Sections of future features, such as [gas] or [patrol], are passed on as they are.
    for key, value in given.items():
        if key not in settings:
            settings[key] = SimpleNamespace(**value) if isinstance(value, dict) else value
    return SimpleNamespace(**settings)
