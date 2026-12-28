"""The thinking part. Every brain offers the same five functions:

  check()                     raise BrainError if it cannot be reached
  transcribe(pcm)             16 kHz speech to text
  chat(messages, image=None)  yields the answer piece by piece; image is a JPEG
  speech(text)                text to (pcm, rate)
  voice_id                    changes when the voice changes (for saved speech)

messages is a list of {"role": "system" | "user" | "assistant", "content": text}.
"""
import json

from ..errors import RobotError


class BrainError(RobotError):
    """The AI server or its voice cannot be used right now."""


def make_brain(settings):
    kind = settings.brain.provider
    if kind == "local":
        from .local import LocalBrain
        return LocalBrain(settings.local)
    if kind == "gemini":
        from .gemini import GeminiBrain
        return GeminiBrain(settings.gemini)
    raise RobotError(f'config.toml: provider "{kind}" is unknown. Use "local" or "gemini".')


def error_text(error):
    """The readable reason inside a server's error answer."""
    try:
        body = json.loads(error.read())
        reason = body.get("error", body) if isinstance(body, dict) else body
        return str(reason.get("message", reason) if isinstance(reason, dict) else reason)[:300]
    except (ValueError, OSError):
        return str(error.reason)


def events_in(response):
    """The JSON objects of a server-sent event stream."""
    for line in response:
        line = line.decode("utf-8", errors="replace").strip()
        if line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                return
            try:
                yield json.loads(data)
            except ValueError:
                raise BrainError("The AI server sent something I cannot read.") from None
