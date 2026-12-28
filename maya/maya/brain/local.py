"""Your own AI server. Works with server/maya_server.py and every OpenAI-style server."""
import base64
import http.client
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from ..hardware.audio import SPEECH_RATE, from_wav, to_wav
from ..words import without_thoughts
from . import BrainError, error_text, events_in

# A server at home is reached directly, never through a proxy.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

BEACON_PORT = 8101                         # maya_server.py calls here every two seconds


def find_server(seconds=5):
    """Listen for maya_server.py in the home network. Return its url or None."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as ear:
        try:
            ear.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            ear.bind(("", BEACON_PORT))
            end = time.monotonic() + seconds
            while (left := end - time.monotonic()) > 0:
                ear.settimeout(left)
                data, (address, _) = ear.recvfrom(1000)
                try:
                    return f"http://{address}:{int(json.loads(data)['maya_server'])}/v1"
                except (ValueError, KeyError, TypeError):
                    continue               # something else in the network
        except OSError:                    # also: the time is over
            pass
    return None


def reach(url):
    """Raise OSError if nobody listens there. Quick, unlike a request that may take minutes."""
    place = urllib.parse.urlsplit(url)
    if place.scheme not in ("http", "https") or not place.hostname:
        raise BrainError(f"config.toml: this is not a web address: {url}")
    port = place.port or (443 if place.scheme == "https" else 80)
    socket.create_connection((place.hostname, port), timeout=3).close()


class LocalBrain:
    def __init__(self, settings):
        self.settings = settings
        self.url = "" if settings.url in ("", "auto") else settings.url.rstrip("/")
        self._searching = threading.Lock()
        self.voice_id = (f"local {settings.text_to_speech_url} {settings.text_to_speech_model} "
                         f"{settings.voice}")

    def _server(self, other=""):
        """The address of a server that surely listens."""
        with self._searching:              # several threads need it at the same moment
            return self._find(other)

    def _find(self, other):
        url, problem = (other or self.url).rstrip("/"), "I do not hear it in the Wi-Fi"
        if url:
            try:
                reach(url)
                return url
            except OSError as error:
                problem = f"{url}: {error}"
        # The PC may have a new address. A secret api_key is never sent to a new address.
        if not other and not (self.url and self.settings.api_key):
            found = find_server()
            if found:
                try:
                    reach(found)
                except OSError:
                    raise BrainError(
                        f"I found your PC ({found}), but Windows does not let me in. On the PC, "
                        "double-click allow_firewall.bat in the server folder.") from None
                print(f"Found the AI server: {found}")
                self.url = found
                return found
        raise BrainError(
            f"I cannot reach the AI server ({problem}). Check on the PC: does the window of "
            "start_server.bat say that hearing and voice are ready? Are the PC and the Pi in the "
            "same Wi-Fi (not a guest Wi-Fi)? Then run allow_firewall.bat in the server folder.")

    def _open(self, path, body=None, kind="application/json", timeout=120, server=""):
        address = self._server(server) + path
        headers = {"Content-Type": kind} if body is not None else {}
        if self.settings.api_key:
            headers["Authorization"] = "Bearer " + self.settings.api_key
        try:
            request = urllib.request.Request(address, data=body, headers=headers)
            return OPENER.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            raise BrainError(f"The AI server says: {error_text(error)}") from None
        except (OSError, http.client.HTTPException) as error:
            raise BrainError(f"The AI server does not answer: {error}") from None

    def _read(self, *args, **options):
        try:
            with self._open(*args, **options) as response:
                return response.read()
        except (OSError, http.client.HTTPException) as error:
            raise BrainError(f"The AI server stopped answering: {error}") from None

    def check(self):
        self._read("/models", timeout=10)

    def transcribe(self, pcm):
        mark = uuid.uuid4().hex
        fields = {"model": self.settings.speech_to_text_model, "response_format": "json"}
        body = b"".join(
            f'--{mark}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
            for name, value in fields.items())
        body += (f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"'
                 "\r\nContent-Type: audio/wav\r\n\r\n").encode()
        body += to_wav(pcm, SPEECH_RATE) + f"\r\n--{mark}--\r\n".encode()
        answer = self._read("/audio/transcriptions", body,
                            f"multipart/form-data; boundary={mark}",
                            server=self.settings.speech_to_text_url)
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
            with self._open("/chat/completions", json.dumps(body).encode(),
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
        return from_wav(self._read("/audio/speech", json.dumps({
            "model": self.settings.text_to_speech_model, "voice": self.settings.voice,
            "input": text, "response_format": "wav"}).encode(),
            server=self.settings.text_to_speech_url))
