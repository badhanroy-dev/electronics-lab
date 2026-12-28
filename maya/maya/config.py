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
    "screen": {"spi_hz": 16_000_000, "spi_mode": 3, "invert_colours": True, "fps": 30},
    "camera": {"rotate": 0, "countdown": True},
}


def _check(name, value, default):
    """A clear message now is better than a strange error later."""
    numbers = (int, float)
    if isinstance(default, numbers) and not isinstance(default, bool):
        good = isinstance(value, numbers) and not isinstance(value, bool)
    else:
        good = isinstance(value, type(default))
    if not good:
        raise RobotError(f"config.toml: {name} = {value!r} has the wrong form. "
                         f"It should look like {default!r}.")


def load(path=None):
    path = path or os.path.join(FOLDER, "config.toml")
    try:
        with open(path, encoding="utf-8-sig") as f:    # Windows Notepad may add a BOM
            given = tomllib.loads(f.read())
    except FileNotFoundError:
        given = {}
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise RobotError(f"config.toml has a typing mistake: {error}") from None

    settings = {}
    for key, default in DEFAULTS.items():
        value = given.get(key, default)
        if isinstance(default, dict):
            if not isinstance(value, dict):
                raise RobotError(f"config.toml: [{key}] must be a section.")
            for name, normal in default.items():
                _check(f"[{key}] {name}", value.get(name, normal), normal)
            settings[key] = SimpleNamespace(**{**default, **value})
        else:
            _check(key, value, default)
            settings[key] = value
    # Sections of future features, such as [gas] or [patrol], are passed on as they are.
    for key, value in given.items():
        if key not in settings:
            settings[key] = SimpleNamespace(**value) if isinstance(value, dict) else value
    return SimpleNamespace(**settings)
