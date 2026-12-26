#!/usr/bin/env python3
"""Talking Robbi: microphone + Gemini + speaker + face on the screen.

Run robbi_test.py first (it sets up the sound driver and SPI).
Then open this file in Geany on the Pi and press F5 (Execute).

You need a Gemini API key: https://aistudio.google.com/apikey
The program asks for it once and keeps it only on this Pi.
"""
import base64
import collections
import getpass
import importlib.util
import io
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import wave

for _module in ("numpy", "PIL", "spidev", "gpiozero"):
    if importlib.util.find_spec(_module) is None:
        raise SystemExit(f"{_module} is missing. Run robbi_test.py first.")

import numpy as np
from PIL import Image, ImageDraw

# ---- Settings you may want to change ----
VOLUME = 0.7                 # speaker loudness, 0.1 to 1.0 (+ and - also change it)
SPEECH_ABOVE_NOISE = 10      # dB. Lower (6) if it misses you, higher (15) if noise triggers it
END_SILENCE = 1.0            # seconds of silence that end your sentence
VOICE = "Puck"               # Gemini voice, for example Puck, Kore, Zephyr, Leda
CHAT_MODEL = "gemini-3.5-flash-lite"
VOICE_MODEL = "gemini-3.8-flash-lite-tts"
PERSONALITY = (
    "You are Robbi, a small friendly robot with a face, a microphone and a speaker. "
    "You are cheerful, curious and a little playful. The user speaks to you. "
    "Answer in the same language the user speaks, in one to three short sentences. "
    "Your reply is read aloud, so use plain words with no markdown, lists or emoji. "
    "You cannot move, see, or look things up yet. Say so if asked, and never invent it.")

# ---- Screen: keep the same values that worked in robbi_test.py ----
SPI_HZ = 16_000_000
SPI_MODE = 3
INVERT_COLOURS = True
PIN_DC = 25
PIN_RES = 24
SIZE = 240

# ---- Fixed values ----
MIC_RATE = 48000             # the I2S sound driver only runs at 48 kHz
SEND_RATE = 16000            # rate of the audio sent to Gemini
CHUNK = MIC_RATE // 20       # 0.05 seconds
MAX_SPEECH = 20              # seconds
CARDS_FILE = "/proc/asound/cards"
HOME = os.path.expanduser("~/.robbi")
KEY_FILE = os.path.join(HOME, "gemini_key")
API = "https://generativelanguage.googleapis.com/v1beta/models/"
FACES_URL = ("https://raw.githubusercontent.com/ace-builder/Robbi/"
             "e23e411280acd0e571aea04526f905580138dd11/software/assets/images/faces/")
FACES = ("neutral", "happy", "joyful", "surprised", "sleepy",
         "listen", "thinking", "speaking", "error")
MOODS = ["neutral", "happy", "joyful", "surprised", "sleepy"]


class RobbiError(Exception):
    """A problem with a message that is ready to show."""


# ----------------------------------------------------------------- screen
class Screen:
    def __init__(self):
        import spidev
        from gpiozero import OutputDevice
        self.dc = OutputDevice(PIN_DC)
        self.res = OutputDevice(PIN_RES, initial_value=True)
        self.spi = spidev.SpiDev()
        self.spi.open(0, 0)
        self.spi.max_speed_hz = SPI_HZ
        self.spi.mode = SPI_MODE
        self.current = None

        time.sleep(0.05)
        self.res.off()
        time.sleep(0.05)
        self.res.on()
        time.sleep(0.15)
        self.command(0x01)                 # software reset
        time.sleep(0.15)
        self.command(0x11)                 # wake up
        time.sleep(0.15)
        self.command(0x3A, [0x55])         # 16-bit colour
        self.command(0x36, [0x00])         # normal direction, RGB
        self.command(0x21 if INVERT_COLOURS else 0x20)
        self.command(0x13)                 # normal mode
        self.command(0x29)                 # display on
        self.faces = {name: self.pixels(load_face(name)) for name in FACES}

    def command(self, code, data=()):
        self.dc.off()
        self.spi.writebytes([code])
        if data:
            self.dc.on()
            self.spi.writebytes(list(data))

    @staticmethod
    def pixels(image):
        rgb = np.asarray(image.convert("RGB"), dtype=np.uint16)
        r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        value = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
        return value.astype(">u2").tobytes()

    def face(self, name):
        if name == self.current:
            return
        last = SIZE - 1
        self.command(0x2A, [0, 0, 0, last])
        self.command(0x2B, [0, 0, 0, last])
        self.command(0x2C)
        self.dc.on()
        self.spi.writebytes2(self.faces[name])
        self.current = name

    def close(self):
        self.command(0x28)                 # display off
        self.spi.close()
        self.dc.close()
        self.res.close()


def load_face(name):
    """Robbi's own face picture, downloaded once. A simple face if offline."""
    path = os.path.join(HOME, "faces", name + ".png")
    try:
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with urllib.request.urlopen(FACES_URL + name + ".png", timeout=15) as reply:
                data = reply.read()
            Image.open(io.BytesIO(data)).verify()
            with open(path + ".part", "wb") as f:
                f.write(data)
            os.replace(path + ".part", path)
        picture = Image.open(path).convert("RGB")
    except Exception:
        return drawn_face(name)
    # The pictures are 280 x 240. Fit the full width on this square screen.
    height = SIZE * picture.height // picture.width
    image = Image.new("RGB", (SIZE, SIZE), picture.getpixel((2, 2)))
    image.paste(picture.resize((SIZE, height)), (0, (SIZE - height) // 2))
    return image


def drawn_face(name):
    image = Image.new("RGB", (SIZE, SIZE), (174, 208, 208))
    draw = ImageDraw.Draw(image)
    dark = (30, 40, 40)
    for x in (45, 145):
        if name == "sleepy":
            draw.arc((x, 70, x + 50, 110), 0, 180, fill=dark, width=7)
        else:
            draw.ellipse((x, 60, x + 50, 110), fill=dark)
    if name in ("speaking", "surprised", "joyful"):
        draw.ellipse((100, 140, 140, 185), fill=dark)
    elif name == "error":
        draw.arc((80, 160, 160, 210), 200, 340, fill=dark, width=8)
    elif name in ("neutral", "thinking", "sleepy"):
        draw.line((90, 165, 150, 165), fill=dark, width=8)
    else:
        draw.arc((80, 125, 160, 185), 20, 160, fill=dark, width=8)
    return image


# ------------------------------------------------------------------ sound
def device():
    try:
        with open(CARDS_FILE) as f:
            for line in f:
                if "googlevoi" in line and "[" in line:
                    card = line.split("[", 1)[1].split("]", 1)[0].strip()
                    return f"plughw:CARD={card},DEV=0"
    except OSError:
        pass
    raise RobbiError("The sound driver is not loaded. Run robbi_test.py first.")


def band(samples, rate, low, high):
    spectrum = np.fft.rfft(samples - samples.mean())
    hz = np.fft.rfftfreq(len(samples), 1 / rate)
    spectrum[(hz < low) | (hz > high)] = 0
    return np.fft.irfft(spectrum, len(samples))


def make_loud(samples, rate, peak):
    """Raise speech to a strong, even level. Loud parts are rounded, not cut."""
    size = rate // 20
    if len(samples) < size:
        return samples
    pieces = samples[: len(samples) // size * size].reshape(-1, size)
    level = np.percentile(np.sqrt((pieces ** 2).mean(axis=1)), 85)
    if level < 1e-7:
        return samples
    gain = min(1000.0, 0.35 * peak / level)
    return peak * np.tanh(samples * gain / peak)


def to_wav(samples, rate):
    data = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    memory = io.BytesIO()
    with wave.open(memory, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(data)
    return memory.getvalue()


CHUNK_WINDOW = np.hanning(CHUNK)
CHUNK_HZ = np.fft.rfftfreq(CHUNK, 1 / MIC_RATE)
CHUNK_VOICE = (CHUNK_HZ >= 200) & (CHUNK_HZ <= 4000)


def chunk_level(chunk):
    """Loudness of the voice range in dB."""
    power = np.abs(np.fft.rfft((chunk - chunk.mean()) * CHUNK_WINDOW)) ** 2
    return 10 * np.log10(power[CHUNK_VOICE].sum() / CHUNK ** 2 + 1e-14)


def listen(screen, wait):
    """Record one spoken sentence at 16 kHz. None if nobody spoke.

    wait is how many seconds to wait for speech; None waits for ever.
    """
    command = ["arecord", "-q", "-D", device(), "-t", "raw", "-f", "S32_LE",
               "-r", str(MIC_RATE), "-c", "2"]
    recorder = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        def read_chunk():
            data = recorder.stdout.read(CHUNK * 8)
            if len(data) < CHUNK * 8:
                reason = recorder.stderr.read().decode(errors="replace").strip()
                raise RobbiError(f"The microphone stopped: {reason or 'no data'}")
            return np.frombuffer(data, dtype="<i4")[::2] / 2**31    # left channel

        for _ in range(10):                # skip the mic's start-up click
            read_chunk()
        room = [read_chunk() for _ in range(8)]
        if all(chunk.max() - chunk.min() < 1e-7 for chunk in room):
            raise RobbiError("The mic sends no data. Check its wires with robbi_test.py.")
        noise = float(np.median([chunk_level(chunk) for chunk in room]))

        screen.face("listen")
        print("Listening... speak now.")
        before = collections.deque(room, maxlen=10)    # keeps the start of the first word
        speech, loud, silent, waited = [], 0, 0, 0.0
        while True:
            chunk = read_chunk()
            level = chunk_level(chunk)
            is_loud = level > noise + SPEECH_ABOVE_NOISE
            if not speech:
                before.append(chunk)
                waited += 0.05
                loud = loud + 1 if is_loud else 0
                if level < noise:
                    noise += 0.3 * (level - noise)     # the room got quieter
                else:
                    noise += 0.01 * (level - noise)    # slowly follow a louder room
                if loud >= 3:
                    speech = list(before)
                elif wait is not None and waited >= wait:
                    return None
            else:
                speech.append(chunk)
                silent = 0 if is_loud else silent + 1
                if silent * 0.05 >= END_SILENCE or len(speech) * 0.05 >= MAX_SPEECH:
                    break
    finally:
        recorder.kill()
        recorder.wait()
        recorder.stdout.close()
        recorder.stderr.close()

    sound = band(np.concatenate(speech), MIC_RATE, 100, 7500)
    return make_loud(sound[:: MIC_RATE // SEND_RATE], SEND_RATE, 0.9)


def speak(screen, samples, rate, end_face="happy"):
    """Play a voice and move Robbi's mouth with it."""
    sound = make_loud(samples, rate, VOLUME)
    pause = np.zeros(rate // 5)            # lets the amplifier switch on
    sound = np.concatenate([pause, sound, pause])
    step = rate // 8
    levels = [float(np.sqrt((sound[i:i + step] ** 2).mean()))
              for i in range(0, len(sound), step)]
    limit = 0.35 * max(levels)
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "voice.wav")
        with open(path, "wb") as f:
            f.write(to_wav(sound, rate))
        player = subprocess.Popen(["aplay", "-q", "-D", device(), path],
                                  stderr=subprocess.PIPE, text=True)
        try:
            start = time.monotonic()
            while player.poll() is None:
                elapsed = time.monotonic() - start
                if elapsed > len(sound) / rate + 10:
                    raise RobbiError("The speaker is not responding.")
                index = int(elapsed * 8)
                is_open = index < len(levels) and levels[index] > limit
                # Alternate while loud, so the mouth moves in long words too.
                screen.face("speaking" if is_open and index % 3 != 2 else "neutral")
                time.sleep(0.04)
        finally:
            if player.poll() is None:
                player.kill()
            _, errors = player.communicate()
        if player.returncode:
            raise RobbiError(f"The speaker failed: {errors.strip()}")
    screen.face(end_face)


# ----------------------------------------------------------------- Gemini
class Gemini:
    def __init__(self, key):
        self.key = key
        self.history = collections.deque(maxlen=20)    # the last 10 exchanges

    def call(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        for attempt in range(3):
            request = urllib.request.Request(API + path, data=data, headers={
                "x-goog-api-key": self.key, "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=60) as reply:
                    return json.load(reply)
            except urllib.error.HTTPError as error:
                code = error.code
                text = error.read().decode(errors="replace")
                if code in (500, 502, 503, 504) and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise RobbiError(explain(code, text)) from None
            except OSError as error:       # no network, DNS, TLS or timeout
                if attempt < 1:
                    time.sleep(1)
                    continue
                reason = getattr(error, "reason", error)
                raise RobbiError("Could not reach Gemini. Check the Wi-Fi and the "
                                 f"Pi's date and time. ({reason})") from None

    def check(self):
        """Check the key and both models. This uses no quota."""
        self.call(CHAT_MODEL)
        self.call(VOICE_MODEL)

    def reply(self, sound):
        """Send a recording. Return (what was heard, answer, mood)."""
        audio = base64.b64encode(to_wav(sound, SEND_RATE)).decode()
        schema = {
            "type": "object",
            "properties": {
                "heard": {"type": "string", "description":
                          "Exact words the user said. Empty if there is no clear speech."},
                "reply": {"type": "string", "description":
                          "Robbi's spoken answer. Empty if heard is empty."},
                "mood": {"type": "string", "enum": MOODS}},
            "required": ["heard", "reply", "mood"]}
        result = self.call(CHAT_MODEL + ":generateContent", {
            "systemInstruction": {"parts": [{"text": PERSONALITY}]},
            "contents": [*self.history, {"role": "user", "parts": [
                {"inlineData": {"mimeType": "audio/wav", "data": audio}}]}],
            "generationConfig": {
                "maxOutputTokens": 2048,
                "responseFormat": {"text": {"mimeType": "APPLICATION_JSON",
                                            "schema": schema}}}})
        text = "".join(part["text"] for part in answer_parts(result)
                       if "text" in part and not part.get("thought"))
        try:
            answer = json.loads(text)
            heard, reply = str(answer["heard"]).strip(), str(answer["reply"]).strip()
            mood = answer["mood"]
        except (ValueError, KeyError, TypeError):
            raise RobbiError("Gemini sent an answer I could not read. Try again.") from None
        if heard and reply:
            self.history.append({"role": "user", "parts": [{"text": heard}]})
            self.history.append({"role": "model", "parts": [{"text": text}]})
        return heard, reply, mood if mood in MOODS else "happy"

    def voice(self, text):
        """Turn text into speech. Return (samples, rate)."""
        result = self.call(VOICE_MODEL + ":generateContent", {
            "contents": [{"role": "user", "parts": [{"text": text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"voice": VOICE}}}})
        for part in answer_parts(result):
            if "inlineData" in part:
                blob = part["inlineData"]
                return decode_audio(base64.b64decode(blob["data"]), blob.get("mimeType", ""))
        raise RobbiError("Gemini sent no voice. Try again.")


def answer_parts(result):
    candidates = result.get("candidates") or []
    parts = candidates[0].get("content", {}).get("parts") if candidates else None
    if not parts:
        reason = (candidates[0].get("finishReason") if candidates else
                  result.get("promptFeedback", {}).get("blockReason"))
        raise RobbiError(f"Gemini gave no answer ({reason or 'empty reply'}). Try again.")
    return parts


def decode_audio(data, mime):
    """Accept a WAV file or raw 16-bit audio."""
    rate, channels = 24000, 1
    if data[:4] == b"RIFF":
        with wave.open(io.BytesIO(data)) as f:
            if f.getsampwidth() != 2:
                raise RobbiError("Gemini sent an unknown sound format.")
            rate, channels = f.getframerate(), f.getnchannels()
            data = f.readframes(f.getnframes())
    else:
        found = re.search(r"rate=(\d+)", mime)
        if found:
            rate = int(found.group(1))
    data = data[: len(data) // (2 * channels) * (2 * channels)]
    if not data:
        raise RobbiError("Gemini sent an empty voice. Try again.")
    return np.frombuffer(data, dtype="<i2").reshape(-1, channels).mean(axis=1) / 32768, rate


def explain(code, text):
    try:
        message = json.loads(text)["error"]["message"]
    except (ValueError, KeyError, TypeError):
        message = text[:200]
    if code == 429:
        return "Gemini's usage limit is reached. Wait a minute, or try tomorrow. " + message
    if "api key" in message.lower() or code == 401:
        return "BAD_KEY"
    if code == 404:
        return "This Gemini model is not available. Change it at the top of the file. " + message
    return f"Gemini error {code}: {message}"


def connect():
    """Get a working API key and return Gemini."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key and os.path.exists(KEY_FILE):
        with open(KEY_FILE) as f:
            key = f.read().strip()
    while True:
        typed = not key
        if typed:
            print("\nPaste your Gemini API key and press Enter.")
            print("Nothing shows while you paste. Get a key at https://aistudio.google.com/apikey")
            key = getpass.getpass("Key: ").strip()
            if not key:
                continue
            if not (key.isascii() and key.isprintable()) or " " in key:
                print("That does not look like a key. Copy it again.")
                key = ""
                continue
        print("Checking the key...")
        gemini = Gemini(key)
        try:
            gemini.check()
        except RobbiError as error:
            if str(error) != "BAD_KEY":
                raise
            print("Gemini did not accept this key.")
            key = ""
            continue
        if typed:
            os.makedirs(HOME, exist_ok=True)
            handle = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(handle, "w") as f:
                f.write(key)
            os.chmod(KEY_FILE, 0o600)
        return gemini


# ------------------------------------------------------------------- main
def talk_once(screen, gemini, wait):
    """One question and answer. False if nobody spoke."""
    screen.face("neutral")
    sound = listen(screen, wait)
    if sound is None:
        print("I did not hear anything.")
        screen.face("neutral")
        return False
    screen.face("thinking")
    print("Thinking...")
    heard, reply, mood = gemini.reply(sound)
    if not heard or not reply:
        print("I could not understand that.")
        screen.face("neutral")
        return False
    print("You:  ", heard)
    print("Robbi:", reply)
    samples, rate = gemini.voice(reply)
    speak(screen, samples, rate, mood)
    return True


def mic_check(screen):
    print("Say something. You will hear it back at the new, louder level.")
    sound = listen(screen, 10)
    if sound is None:
        print("I did not hear anything.")
    else:
        speak(screen, sound, SEND_RATE)
    screen.face("neutral")


def safely(screen, function, *arguments):
    """Run one step. Show a problem instead of closing the program."""
    try:
        function(*arguments)
        return True
    except RobbiError as error:
        message = str(error)
        if message == "BAD_KEY":
            message = "Gemini no longer accepts the key. Restart the program to enter a new one."
        print("Problem:", message)
        screen.face("error")
        time.sleep(2)
        screen.face("neutral")
        return False


def hands_free(screen, gemini):
    print("Hands-free mode. Just talk. Press Ctrl+C to go back to the menu.")
    problems = 0
    try:
        while problems < 3:
            problems = 0 if safely(screen, talk_once, screen, gemini, None) else problems + 1
        print("Stopped after three problems in a row.")
    except KeyboardInterrupt:
        print("\nBack to the menu.")
        screen.face("neutral")


def main():
    global VOLUME
    print("=== TALKING ROBBI ===")
    device()
    gemini = connect()
    print("Loading the faces...")
    screen = Screen()
    try:
        screen.face("happy")
        while True:
            print("\nEnter = talk   h = hands-free   m = mic check   "
                  f"+ / - = volume ({VOLUME:.1f})   q = quit")
            choice = input("> ").strip().lower()
            if choice == "q":
                break
            if choice == "":
                safely(screen, talk_once, screen, gemini, 10)
            elif choice == "h":
                hands_free(screen, gemini)
            elif choice == "m":
                safely(screen, mic_check, screen)
            elif choice in ("+", "-"):
                VOLUME = round(min(1.0, max(0.1, VOLUME + (0.1 if choice == "+" else -0.1))), 1)
    finally:
        screen.close()


if __name__ == "__main__":
    try:
        main()
    except RobbiError as problem:
        print("Problem:", problem)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
