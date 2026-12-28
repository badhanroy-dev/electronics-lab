"""Your own AI server. Works with server/maya_server.py and every OpenAI-style server."""
import base64
import http.client
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import uuid

from ..hardware.audio import SPEECH_RATE, from_wav, to_wav
from ..words import without_thoughts
from . import BrainError, error_text, events_in

# A server at home is reached directly, never through a proxy.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class LocalBrain:
    def __init__(self, settings):
        self.settings = settings
        self.url = settings.url.rstrip("/")
        self.hear_url = (settings.speech_to_text_url or self.url).rstrip("/")
        self.voice_url = (settings.text_to_speech_url or self.url).rstrip("/")
        self.voice_id = f"local {self.voice_url} {settings.text_to_speech_model} {settings.voice}"

    def _open(self, address, body=None, kind="application/json", timeout=120):
        headers = {"Content-Type": kind} if body is not None else {}
        if self.settings.api_key:
            headers["Authorization"] = "Bearer " + self.settings.api_key
        try:
            request = urllib.request.Request(address, data=body, headers=headers)
            # An answer may take minutes, but a PC that is on opens the line at once.
            place = urllib.parse.urlsplit(address)
            port = place.port or (443 if place.scheme == "https" else 80)
            socket.create_connection((place.hostname, port), timeout=5).close()
            return OPENER.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            raise BrainError(f"The AI server says: {error_text(error)}") from None
        except ValueError:
            raise BrainError(f"config.toml: this is not a web address: {address}") from None
        except (OSError, http.client.HTTPException) as error:
            reason = getattr(error, "reason", error)
            raise BrainError(f"I cannot reach the AI server at {address.split('/v1')[0]} ({reason}). "
                             "Is the PC on, is start_server.bat running, does the Windows "
                             "firewall allow it, and is the url in config.toml right?") from None

    def _read(self, *args, **options):
        try:
            with self._open(*args, **options) as response:
                return response.read()
        except (OSError, http.client.HTTPException) as error:
            raise BrainError(f"The AI server stopped answering: {error}") from None

    def check(self):
        self._read(self.url + "/models", timeout=5)

    def transcribe(self, pcm):
        mark = uuid.uuid4().hex
        fields = {"model": self.settings.speech_to_text_model, "response_format": "json"}
        body = b"".join(
            f'--{mark}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
            for name, value in fields.items())
        body += (f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"'
                 "\r\nContent-Type: audio/wav\r\n\r\n").encode()
        body += to_wav(pcm, SPEECH_RATE) + f"\r\n--{mark}--\r\n".encode()
        answer = self._read(self.hear_url + "/audio/transcriptions", body,
                            f"multipart/form-data; boundary={mark}")
        try:
            text = json.loads(answer)["text"]
        except (ValueError, KeyError, TypeError):
            raise BrainError("The speech server sent something I cannot read.") from None
        # Whisper writes noises as [BLANK_AUDIO], (music) or *sighs*.
        return re.sub(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|♪", "", text).strip()

    def chat(self, messages, image=None):
        return without_thoughts(self._chat(messages, image))

    def _chat(self, messages, image):
        model = self.settings.chat_model
        if image is not None:
            model = self.settings.vision_model
            picture = "data:image/jpeg;base64," + base64.b64encode(image).decode()
            messages = [*messages[:-1], {"role": "user", "content": [
                {"type": "text", "text": messages[-1]["content"]},
                {"type": "image_url", "image_url": {"url": picture}}]}]
        body = {"model": model, "messages": messages, "stream": True, "max_tokens": 300}
        if self.settings.thinking:
            body["max_tokens"] = 3000      # the thoughts count too
        else:
            body["reasoning_effort"] = "none"
        spoke = thought = False
        try:
            with self._open(self.url + "/chat/completions", json.dumps(body).encode(),
                            timeout=300) as response:
                for event in events_in(response):
                    if event.get("error"):
                        raise BrainError(f"The AI server says: {event['error']}")
                    for choice in event.get("choices") or ():
                        delta = choice.get("delta") or {}
                        thought = thought or bool(delta.get("reasoning"))
                        if delta.get("content"):
                            spoke = True
                            yield delta["content"]
        except (OSError, http.client.HTTPException) as error:
            raise BrainError(f"The AI server stopped answering: {error}") from None
        if thought and not spoke:
            raise BrainError(f"{model} only thought and gave no answer. Use a model that does not "
                             'think, such as "qwen3.5:9b", as chat_model in config.toml.')

    def speech(self, text):
        return from_wav(self._read(self.voice_url + "/audio/speech", json.dumps({
            "model": self.settings.text_to_speech_model, "voice": self.settings.voice,
            "input": text, "response_format": "wav"}).encode()))
