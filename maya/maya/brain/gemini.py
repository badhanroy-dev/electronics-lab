"""Google Gemini, as a spare for the days when your PC is off. Needs internet and a key."""
import base64
import getpass
import http.client
import json
import os
import re
import urllib.error
import urllib.request

from ..hardware.audio import SPEECH_RATE, from_wav, to_wav
from . import BrainError, error_text, events_in

API = "https://generativelanguage.googleapis.com/v1beta/models"
KEY_FILE = os.path.expanduser("~/.robbi/gemini_key")


class GeminiBrain:
    def __init__(self, settings):
        self.settings = settings
        self.voice_id = f"gemini {settings.voice_model} {settings.voice}"
        self.key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not self.key and os.path.exists(KEY_FILE):
            with open(KEY_FILE) as f:
                self.key = f.read().strip()
        if not self.key:
            self._ask_key()

    def _ask_key(self):
        print("\nPaste your Gemini API key and press Enter. Nothing shows while you paste.")
        while not (self.key.isascii() and self.key.isprintable() and self.key):
            self.key = getpass.getpass("Key: ").strip()
        os.makedirs(os.path.dirname(KEY_FILE), mode=0o700, exist_ok=True)
        handle = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(handle, "w") as f:
            f.write(self.key)

    def _open(self, path, body=None, timeout=60):
        request = urllib.request.Request(
            f"{API}{path}", data=None if body is None else json.dumps(body).encode(),
            headers={"x-goog-api-key": self.key, "Content-Type": "application/json"})
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            raise BrainError(f"Gemini says: {error_text(error)}") from None
        except (OSError, http.client.HTTPException) as error:
            raise BrainError(f"I cannot reach Gemini: {error}") from None

    def _parts(self, path, body):
        """Send a request. Yield the parts of the answer."""
        try:
            with self._open(path, body) as response:
                answers = events_in(response) if "alt=sse" in path else [json.load(response)]
                for answer in answers:
                    for candidate in answer.get("candidates") or ():
                        yield from (candidate.get("content") or {}).get("parts") or ()
        except (OSError, ValueError, http.client.HTTPException) as error:
            raise BrainError(f"Gemini stopped answering: {error}") from None

    def check(self):
        with self._open("?pageSize=1", timeout=10) as response:
            response.read()

    def transcribe(self, pcm):
        audio = base64.b64encode(to_wav(pcm, SPEECH_RATE)).decode()
        parts = self._parts(f"/{self.settings.chat_model}:generateContent", {"contents": [
            {"role": "user", "parts": [
                {"text": "Write down exactly the words spoken in this recording, in their own "
                         "language. Write only the words. If nobody speaks, write nothing."},
                {"inlineData": {"mimeType": "audio/wav", "data": audio}}]}]})
        return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()

    def chat(self, messages, image=None):
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = [{"role": "model" if m["role"] == "assistant" else "user",
                     "parts": [{"text": m["content"]}]}
                    for m in messages if m["role"] != "system"]
        if image is not None:
            contents[-1]["parts"].append({"inlineData": {
                "mimeType": "image/jpeg", "data": base64.b64encode(image).decode()}})
        body = {"contents": contents, "generationConfig": {"maxOutputTokens": 2048}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        path = f"/{self.settings.chat_model}:streamGenerateContent?alt=sse"
        for part in self._parts(path, body):
            if part.get("text") and not part.get("thought"):
                yield part["text"]

    def speech(self, text):
        for part in self._parts(f"/{self.settings.voice_model}:generateContent", {
                "contents": [{"role": "user", "parts": [{"text": text}]}],
                "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                    "voiceConfig": {"voice": self.settings.voice}}}}):
            blob = part.get("inlineData")
            if blob:
                data = base64.b64decode(blob["data"])
                if data[:4] == b"RIFF":
                    return from_wav(data)
                rate = re.search(r"rate=(\d+)", blob.get("mimeType", ""))
                return data, int(rate.group(1)) if rate else 24000
        raise BrainError("Gemini sent no voice.")
