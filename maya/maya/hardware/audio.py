"""Microphone (INMP441) and speaker (MAX98357A). Use them from the main thread only."""
import collections
import io
import queue
import subprocess
import threading
import time
import wave

import numpy as np

from ..errors import RobotError

MIC_RATE = 48000                           # the I2S sound driver only runs at 48 kHz
SPEECH_RATE = 16000                        # what listen() returns
CHUNK = MIC_RATE // 20                     # 0.05 seconds
MAX_SPEECH = 20                            # seconds
SPEAKER_DELAY = 0.3                        # seconds from sending sound until it is heard
CARDS_FILE = "/proc/asound/cards"


def device():
    try:
        with open(CARDS_FILE) as f:
            for line in f:
                if "googlevoi" in line and "[" in line:
                    card = line.split("[", 1)[1].split("]", 1)[0].strip()
                    return f"plughw:CARD={card},DEV=0"
    except OSError:
        pass
    raise RobotError("The sound driver is not loaded. Run robbi_test.py first.")


class Loudness:
    """Brings speech to a strong, even level while it is still arriving."""

    def __init__(self, peak, level, lowest):
        self.peak, self.level, self.lowest = peak, level, lowest
        self.gain = 0.35 * peak / max(level, lowest)

    def process(self, samples):
        loud = float(np.sqrt((samples ** 2).mean()))
        self.level = max(self.lowest, loud, self.level * 0.997)
        gain = 0.35 * self.peak / self.level
        ramp = np.linspace(self.gain, gain, len(samples))
        self.gain = gain
        return self.peak * np.tanh(samples * ramp / self.peak)


class Downsampler:
    """48 kHz to 16 kHz, piece by piece, without clicks between pieces."""

    def __init__(self, offset):
        taps = np.arange(-48, 49)
        cut = 2 * 7000 / MIC_RATE
        self.filter = cut * np.sinc(cut * taps) * np.hamming(97)
        self.offset = offset               # the mic's constant DC offset
        self.tail = np.zeros(96)

    def process(self, chunk):
        joined = np.concatenate([self.tail, chunk - self.offset])
        self.tail = joined[-96:]
        return np.convolve(joined, self.filter, "valid")[::3]


def to_pcm(samples):
    return (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()


def to_wav(pcm, rate):
    memory = io.BytesIO()
    with wave.open(memory, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(pcm)
    return memory.getvalue()


def from_wav(data):
    """Return (pcm, rate) of a 16-bit WAV file, first channel only."""
    try:
        with wave.open(io.BytesIO(data)) as f:
            rate, channels, width = f.getframerate(), f.getnchannels(), f.getsampwidth()
            pcm = f.readframes(f.getnframes())
    except (wave.Error, EOFError):
        raise RobotError("The voice server sent a sound I cannot read.") from None
    if width != 2 or not pcm:
        raise RobotError("The voice server sent an empty or unknown sound.")
    if channels > 1:
        pcm = np.frombuffer(pcm, "<i2").reshape(-1, channels)[:, 0].tobytes()
    return pcm, rate


def change_rate(pcm, old, new):
    if old == new:
        return pcm
    samples = np.frombuffer(pcm, "<i2")
    places = np.arange(int(len(samples) * new / old)) * old / new
    return np.interp(places, np.arange(len(samples)), samples).astype("<i2").tobytes()


_WINDOW = np.hanning(CHUNK)
_HZ = np.fft.rfftfreq(CHUNK, 1 / MIC_RATE)
_VOICE = (_HZ >= 200) & (_HZ <= 4000)


def chunk_level(chunk):
    """Loudness of the voice range in dB."""
    power = np.abs(np.fft.rfft((chunk - chunk.mean()) * _WINDOW)) ** 2
    return 10 * np.log10(power[_VOICE].sum() / CHUNK ** 2 + 1e-14)


def listen(settings, wait, on_level, on_ready, on_speech, check):
    """Hear one sentence. Return it as 16 kHz PCM, or None if nobody spoke.

    wait       seconds to wait for speech; None waits for ever
    on_level   gets the loudness, 0 to 1
    on_ready   called when the mic is ready
    on_speech  called when somebody starts to speak
    check      called 20 times a second; it may raise an exception to stop listening
    """
    command = ["arecord", "-q", "-D", device(), "-t", "raw", "-f", "S32_LE",
               "-r", str(MIC_RATE), "-c", "2"]
    recorder = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        def read_chunk():
            check()
            data = recorder.stdout.read(CHUNK * 8)
            if len(data) < CHUNK * 8:
                reason = recorder.stderr.read().decode(errors="replace").strip()
                raise RobotError(f"The microphone stopped: {reason or 'no data'}")
            return np.frombuffer(data, dtype="<i4")[::2] / 2**31    # left channel

        for _ in range(8):                 # skip the mic's start-up click
            read_chunk()
        room = [read_chunk() for _ in range(6)]
        if all(chunk.max() - chunk.min() < 1e-7 for chunk in room):
            raise RobotError("The mic sends no data. Check its wires with robbi_test.py.")
        noise = float(np.median([chunk_level(chunk) for chunk in room]))
        on_ready()

        before = collections.deque(room, maxlen=8)     # keeps the start of the first word
        pcm, spoken, loud, silent, voiced, waited = [], 0, 0, 0, 0, 0.0
        shrink = gain = None
        while True:
            chunk = read_chunk()
            level = chunk_level(chunk)
            is_loud = level > noise + settings.speech_above_noise
            on_level(min(1.0, max(0.0, (level - noise - 3) / 35)))
            if not spoken:
                before.append(chunk)
                waited += 0.05
                loud = loud + 1 if is_loud else 0
                # Follow the room's noise: quickly when quieter, slowly when louder.
                noise += (0.3 if level < noise else 0.01) * (level - noise)
                if loud >= 2:
                    offset = float(np.mean([c.mean() for c in room]))
                    start = max(float((c - c.mean()).std()) for c in before)
                    shrink, gain = Downsampler(offset), Loudness(0.9, start, 1e-5)
                    pcm = [to_pcm(gain.process(shrink.process(c))) for c in before]
                    spoken, voiced, silent = len(before), loud, 0
                    on_speech()
                elif wait is not None and waited >= wait:
                    return None
                continue
            pcm.append(to_pcm(gain.process(shrink.process(chunk))))
            spoken += 1
            voiced += is_loud
            silent = 0 if is_loud else silent + 1
            if silent * 0.05 >= settings.end_silence or spoken * 0.05 >= MAX_SPEECH:
                if voiced >= 3:      # short words like "six" have only 0.15 loud seconds
                    return b"".join(pcm)
                spoken, loud = 0, 0    # only a click or a knock
                before.clear()
                before.append(chunk)
    finally:
        recorder.kill()
        recorder.wait()
        recorder.stdout.close()
        recorder.stderr.close()


class Player:
    """Plays sound while it is still arriving, and reports how loud it is right now.

    feed(pcm, mark) may carry a mark. on_mark(mark) is called when that piece is heard.
    """

    def __init__(self, volume, on_level, rate, on_mark=None):
        self.volume, self.on_level, self.rate = volume, on_level, rate
        self.on_mark = on_mark
        self.marks = collections.deque()
        self.pieces = queue.Queue()
        self.loudness = collections.deque()    # (time, loudness) of sound not yet heard
        self.first_heard = None
        self.finished = False
        self.failure = None
        self.gain = Loudness(volume, 0.06, 0.02)
        self.process = subprocess.Popen(
            ["aplay", "-q", "-D", device(), "-t", "raw", "-f", "S16_LE", "-r", str(rate),
             "-c", "1", "--buffer-time=200000"],
            stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        self.thread = threading.Thread(target=self._work, daemon=True)
        self.thread.start()

    def feed(self, pcm, mark=None):
        self.pieces.put((pcm, mark))

    def end(self):
        """No more sound will come."""
        if not self.finished:
            self.finished = True
            self.pieces.put((None, None))

    def _work(self):
        size = self.rate // 20 * 2         # bytes in 0.05 seconds
        left, heard_until = b"", 0.0
        try:
            self.process.stdin.write(bytes(size * 2))    # lets the amplifier switch on
            while True:
                piece, mark = self.pieces.get()
                if mark is not None:
                    self.marks.append((max(time.monotonic() + SPEAKER_DELAY, heard_until), mark))
                left += piece or b""
                while len(left) >= size or (piece is None and len(left) >= 2):
                    part, left = left[:size], left[size:]
                    samples = np.frombuffer(part[:len(part) // 2 * 2], "<i2") / 32768
                    sound = self.gain.process(samples)
                    heard = max(time.monotonic() + SPEAKER_DELAY, heard_until)
                    heard_until = heard + len(samples) / self.rate
                    if self.first_heard is None:
                        self.first_heard = heard
                    loud = float(np.sqrt((sound ** 2).mean())) / (0.4 * self.volume)
                    self.loudness.append((heard, loud))
                    self.process.stdin.write(to_pcm(sound))
                    self.process.stdin.flush()
                if piece is None:
                    self.process.stdin.write(bytes(size * 2))
                    self.process.stdin.close()
                    return
        except (OSError, ValueError) as error:
            self.failure = str(error)

    def tick(self):
        """Report the loudness. Return False when everything was heard."""
        now = time.monotonic()
        while self.loudness and self.loudness[0][0] <= now:
            self.on_level(min(1.0, self.loudness.popleft()[1]))
        while self.marks and self.marks[0][0] <= now:
            self.on_mark(self.marks.popleft()[1])
        code = self.process.poll()
        if code is None and self.failure is None:
            return True
        if code is None:
            self.process.kill()
        errors = self.process.stderr.read().decode(errors="replace").strip()
        if code or self.failure:
            raise RobotError(f"The speaker failed: {errors or self.failure}")
        return False

    def stop(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        self.end()
        self.thread.join(timeout=2)
        for pipe in (self.process.stdin, self.process.stderr):
            try:
                pipe.close()
            except OSError:
                pass


def tones(notes, rate=24000):
    """PCM of simple beeps: a list of (frequency, seconds). Works without any server."""
    parts = []
    for frequency, seconds in notes:
        t = np.arange(int(rate * seconds)) / rate
        fade = np.minimum(1, np.minimum(t, seconds - t) / 0.01)
        parts.append(0.3 * np.sin(2 * np.pi * frequency * t) * fade)
    return to_pcm(np.concatenate(parts))
