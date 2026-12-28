"""The robot that every feature gets. Features use only this object:

  robot.say(text)            speak (a text, or a stream of text pieces)
  robot.hear(wait)           listen for one sentence, returns text or None
  robot.ask(text)            say it, then hear the answer
  robot.alert(text)          from any thread: stop everything and warn now (gas!)
  robot.announce(text)       from any thread: say it when Maya is free
  robot.work(function, ...)  run something slow; an alert can still come through
  robot.pause(seconds)       wait; an alert can still come through
  robot.face  robot.camera  robot.brain  robot.events  robot.settings

say, hear, ask, work and pause belong to the main thread, so call them only from
Feature.handle(). They raise Interrupted for an alert. Let that one pass.
"""
import collections
import hashlib
import os
import queue
import sys
import threading
import time
from contextlib import contextmanager

from . import words
from .config import DATA
from .errors import Interrupted, RobotError
from .hardware import audio

SPEECH_FOLDER = os.path.join(DATA, "speech")
SIREN = [(880, 0.18), (1320, 0.18)] * 4


class Quit(Interrupted):
    """The user wants to close the program."""


class _Typed(Exception):
    pass


class Robot:
    def __init__(self, settings, events, face, camera, brain):
        self.settings, self.events, self.face = settings, events, face
        self.camera, self.brain = camera, brain
        self.features = []
        self.hands_free = settings.hands_free
        self.volume = settings.audio.volume
        self.typed = queue.Queue()         # lines from the keyboard
        self.was_typed = False             # the last answer of hear() came from the keyboard
        self.quit = False
        self._alerts = collections.deque()
        self._alert_lock = threading.Lock()
        self._news = collections.deque()
        self._in_alert = False
        self._busy = 0

    # ---------------------------------------------------------------- alerts
    def alert(self, text):
        """Warn right now, whatever Maya is doing. Safe from any thread."""
        with self._alert_lock:
            if text not in self._alerts:
                self._alerts.append(text)
        self.events.send("alert", text=text)

    def announce(self, text):
        """Say this when Maya is free. Safe from any thread."""
        self._news.append(text)

    def checkpoint(self):
        """Raise Interrupted if there is an alert. Call it often in long work."""
        if self.quit:
            raise Quit
        if self._alerts and not self._in_alert:
            raise Interrupted

    def has_alerts(self):
        return bool(self._alerts)

    def has_news(self):
        return bool(self._news)

    def give_alerts(self):
        """Main loop only: sound the siren, then speak each alert."""
        self._in_alert = True
        try:
            while self._alerts:
                text = self._alerts[0]
                print(f"\n!!! {text}")
                while not self.typed.empty():      # old typing must not silence the alarm
                    self.typed.get()
                self.face.show_face()
                self.face.set("alarm")
                try:
                    # The siren comes first, because it needs no server.
                    self._play([(audio.tones(SIREN), 24000, "")], "alarm", None)
                    self.say(text, "alarm", keep=True)
                except RobotError as error:
                    print(error)
                    self.pause(1)
                with self._alert_lock:
                    self._alerts.popleft()
        finally:
            self._in_alert = False
            self.face.set("idle")

    def give_news(self):
        while self._news:
            self.say(self._news.popleft())

    # ------------------------------------------------------------------ busy
    @contextmanager
    def busy(self):
        """Tell the other features (patrol!) that Maya is occupied."""
        self._busy += 1
        if self._busy == 1:
            self.events.send("busy_started")
        try:
            yield
        finally:
            self._busy -= 1
            if self._busy == 0:
                self.events.send("busy_ended")

    # --------------------------------------------------------------- waiting
    def pause(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.checkpoint()
            time.sleep(0.03)

    def work(self, function, *args):
        """Run something slow in the background and return its result."""
        box = {}

        def run():
            try:
                box["result"] = function(*args)
            except Exception as error:
                box["error"] = error
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        while thread.is_alive():
            self.checkpoint()
            thread.join(0.03)
        if "error" in box:
            raise box["error"]
        return box["result"]

    # --------------------------------------------------------------- hearing
    def hear(self, wait=8, passive=False):
        """Listen for one sentence. Return its text, or None if nobody spoke.

        A line typed in the terminal counts as spoken. passive keeps the normal face,
        and returns "" when the user only presses Enter.
        """
        def check():
            self.checkpoint()
            if not self.typed.empty():
                raise _Typed
            if passive and (not self.hands_free or self._news):
                raise _Typed

        def on_level(level):
            self.face.level = level

        def on_ready():
            if not passive:
                self.face.set("listen")

        self.was_typed = False
        try:
            pcm = audio.listen(self.settings.audio, wait, on_level, on_ready,
                               lambda: None, check)
        except _Typed:
            if self.typed.empty():
                return None
            self.was_typed = True
            return self.typed.get()
        finally:
            self.face.level = 0.0
        if pcm is None:
            return None
        if not passive:
            self.face.set("think")
        text = self.work(self.brain.transcribe, pcm)
        if text and not passive:
            print(f"You:  {text}")
        return text or None

    def ask(self, text, wait=10, keep=False):
        self.say(text, keep=keep)
        return self.hear(wait)

    def mic_check(self):
        """Record a sentence and play it back. Works without the server."""
        def on_level(level):
            self.face.level = level

        def on_ready():
            self.face.set("listen")
            print("Say something. I play it back.")

        pcm = audio.listen(self.settings.audio, 8, on_level, on_ready, lambda: None,
                           self.checkpoint)
        if pcm is None:
            print("I heard nothing. Speak louder, or lower speech_above_noise in config.toml.")
        else:
            print(f"I heard {len(pcm) / 2 / audio.SPEECH_RATE:.1f} seconds.")
            self._play([(pcm, audio.SPEECH_RATE, "")], "happy", None)

    # -------------------------------------------------------------- speaking
    def say(self, text, mood=None, keep=False):
        """Speak. Return what was said.

        text   a text, or an iterator that yields pieces while the AI is still writing
        mood   one of face.MOODS; without it, Maya chooses it from the words
        keep   save the sound on the card: for fixed sentences that come back often
        """
        asked = time.monotonic()
        if self.face.current_mode() != "alarm":
            self.face.set("think")
        ready, stop, said = queue.Queue(), threading.Event(), []

        def prepare():
            """Turn each sentence into sound while the one before it is playing."""
            pieces = iter([text] if isinstance(text, str) else text)
            try:
                for sentence in words.sentences(pieces):
                    if stop.is_set():
                        return
                    spoken = words.clean(sentence)
                    if not any(letter.isalnum() for letter in spoken):
                        continue
                    said.append(spoken)
                    pcm, rate = self._speech(spoken, keep)
                    ready.put((pcm, rate, sentence))
            except Exception as error:
                ready.put(error)
            finally:
                if hasattr(pieces, "close"):
                    pieces.close()
                ready.put(None)

        def sounds():
            while True:
                try:
                    item = ready.get(timeout=0.02)
                except queue.Empty:
                    yield None             # nothing yet
                    continue
                if item is None:
                    return
                if isinstance(item, Exception):
                    raise item
                yield item

        threading.Thread(target=prepare, daemon=True).start()
        try:
            self._play(sounds(), mood, None if keep else asked)
        except RobotError:
            if said:                       # no voice: at least write it
                print(f"{self.settings.name}: {' '.join(said)}")
            raise
        finally:
            stop.set()
        return " ".join(said)

    def _play(self, sounds, mood, asked):
        """Play sounds: (pcm, rate, sentence) each. The words appear as you hear them."""
        player, caption, playing = None, _Caption(self.settings.name), True

        def on_mark(mark):
            sentence, seconds = mark
            if mood != "alarm":
                self.face.set("speak", mood or words.mood_of(sentence))
            caption.start(words.clean(sentence), seconds)

        def on_level(level):
            self.face.level = level

        sounds, failure = iter(sounds), None
        try:
            while playing:
                self.checkpoint()
                if self._user_interrupts():
                    break
                if sounds is not None:
                    try:
                        item = next(sounds)
                        if item:
                            pcm, rate, sentence = item
                            if player is None:
                                player = audio.Player(self.volume, on_level, rate, on_mark)
                            pcm = audio.change_rate(pcm, rate, player.rate)
                            player.feed(pcm, (sentence, len(pcm) / 2 / player.rate))
                    except StopIteration:
                        sounds = None
                    except RobotError as error:
                        sounds, failure = None, error    # first finish what she is saying
                    if sounds is None:
                        if player is None:
                            break
                        player.end()
                if player:
                    playing = player.tick()
                    caption.tick()
                time.sleep(0.015)
            if player and playing is False:
                caption.finish()
        finally:
            caption.close()
            if player:
                player.stop()
                if asked and player.first_heard:
                    print(f"      (she started after {player.first_heard - asked:.1f} s)")
            self.face.level = 0.0
            if mood != "alarm":
                self.face.set("idle", self.face.current_mood())
        if failure:
            raise failure

    def _user_interrupts(self):
        """Typing stops her. A typed text stays for the next hear()."""
        if self.typed.empty():
            return False
        if self.typed.queue[0] == "":
            self.typed.get()
        return True

    def _speech(self, text, keep):
        """The sound of a sentence, from the card if it was saved before."""
        name = hashlib.sha1(f"{self.brain.voice_id}|{text}".encode()).hexdigest()
        path = os.path.join(SPEECH_FOLDER, name + ".wav")
        if keep and os.path.exists(path):
            try:
                with open(path, "rb") as f:
                    return audio.from_wav(f.read())
            except RobotError:
                pass                       # damaged file: make it again
        pcm, rate = self.brain.speech(text)
        if keep:
            fresh = f"{path}.{threading.get_ident()}"
            try:
                os.makedirs(SPEECH_FOLDER, exist_ok=True)
                with open(fresh, "wb") as f:
                    f.write(audio.to_wav(pcm, rate))
                os.replace(fresh, path)
            except OSError as error:       # for example a full card: she can still speak
                print(f"\nI could not save a sentence: {error}")
        return pcm, rate

    def prepare_speech(self, texts):
        """Save fixed sentences now, so that they also work when the PC is off.

        Use it in Feature.start() for alarms. It works in the background and stays silent
        if the server is away.
        """
        def run():
            try:
                for text in texts:
                    for sentence in words.sentences([text]):
                        self._speech(words.clean(sentence), True)
            except (RobotError, OSError):
                pass
        threading.Thread(target=run, daemon=True).start()


class _Caption:
    """Writes each sentence in the terminal while it is spoken."""

    def __init__(self, name):
        self.name, self.text, self.shown = name, "", 0
        self.started, self.seconds, self.open = 0.0, 1.0, False

    def start(self, text, seconds):
        self.finish()
        if not text:
            return
        sys.stdout.write(" " if self.open else f"{self.name}: ")
        self.open = True
        self.text, self.shown = text, 0
        self.started, self.seconds = time.monotonic(), max(0.1, seconds)

    def tick(self):
        part = (time.monotonic() - self.started) / self.seconds
        self._show(int(len(self.text) * min(1.0, part)))

    def finish(self):
        self._show(len(self.text))

    def close(self):
        if self.open:
            print()
            self.open = False

    def _show(self, count):
        if count > self.shown:
            sys.stdout.write(self.text[self.shown:count])
            sys.stdout.flush()
            self.shown = count
