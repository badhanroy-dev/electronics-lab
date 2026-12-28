"""Starts the hardware, loads the features and runs the conversation."""
import fcntl
import importlib
import os
import signal
import sys
import threading
import time
import traceback

from . import config, words
from .brain import BrainError, make_brain
from .errors import Interrupted, RobotError
from .events import Events
from .robot import Quit, Robot

HELP = """
  Enter   talk (while she speaks: stop her)      h   hands-free on or off
  + / -   louder, quieter                        m   microphone check
  f       animation speed                        q   quit
  Or type a sentence instead of saying it.
"""


def load_features(robot):
    """Import maya/features/<name>.py for each name in config.toml."""
    for name in robot.settings.features:
        try:
            module = importlib.import_module(f"maya.features.{name}")
        except ModuleNotFoundError as error:
            if error.name == f"maya.features.{name}":
                raise RobotError(f'config.toml: there is no feature "{name}". '
                                 f"I looked for maya/features/{name}.py") from None
            print(f'"{name}" is off: the Python package {error.name} is missing.')
            continue
        try:
            feature = module.Feature(robot)
            feature.start()
        except RobotError as error:
            print(f'"{name}" is off: {error}')
            continue
        robot.features.append(feature)
    # The companion answers everything that no other feature wants, so it is always last.
    robot.features.sort(key=lambda feature: feature.last)


class Keyboard:
    """Reads lines while Maya talks, listens or draws."""

    def __init__(self, robot):
        self.robot = robot
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        robot = self.robot
        for line in sys.stdin:
            line = line.strip()
            key = line.lower()
            if key == "q":
                robot.quit = True
                return
            if key in ("+", "-"):
                change = 0.1 if key == "+" else -0.1
                robot.volume = round(min(1.0, max(0.1, robot.volume + change)), 1)
                print(f"Volume: {robot.volume:.0%}")
            elif key == "f":
                print(f"Animation: {robot.face.measured_fps:.0f} pictures per second")
            elif key == "h":
                robot.hands_free = not robot.hands_free
                print("Hands-free is", "on: say her name." if robot.hands_free else
                      "off: press Enter to talk.")
            else:
                robot.typed.put(line)


class App:
    def __init__(self, robot):
        self.robot, self.settings = robot, robot.settings
        self.names = [words.normal(name) for name in self.settings.wake_words]
        self.chat_until = 0.0              # until then you need not say her name
        self.server_ok = True
        self.addressed = False             # is the user surely talking to her right now?

    def is_name(self, word):
        """Also "himaya": the AI often writes a greeting and her name as one word."""
        return any(word.endswith(name) and len(word) <= len(name) + 3 for name in self.names)

    def without_name(self, text):
        """(was she called?, the sentence without her name at the start or the end)"""
        parts = text.split()
        places = [i for i, part in enumerate(parts)
                  if any(self.is_name(word) for word in words.words(part))]
        if not places:
            return False, text
        if places[-1] == len(parts) - 1:   # "How are you, Maya?"
            parts.pop()
        if places[0] <= 1:                 # "Maya, ..." or "Hey Maya, ..."
            parts = parts[places[0] + 1:]
        rest = " ".join(parts)
        return True, rest if words.words(rest) else ""

    def wait_for_words(self):
        """Return what somebody says to Maya, or None when it is time to look around again."""
        robot = self.robot
        self.addressed = not robot.hands_free or time.monotonic() < self.chat_until
        if robot.hands_free:
            text = robot.hear(None, passive=True)
            if text is None:
                return None
        else:
            robot.checkpoint()
            if robot.typed.empty():
                time.sleep(0.03)
                return None
            text, robot.was_typed = robot.typed.get(), True
        self.addressed = self.addressed or robot.was_typed
        if robot.was_typed and text.lower() == "m":
            with robot.busy():
                robot.mic_check()
            return None
        if not text:                       # only the Enter key
            return robot.hear(8)
        called, rest = self.without_name(text)
        if not (called or robot.was_typed or time.monotonic() < self.chat_until):
            print(f'      (not for me: "{text}")')
            return None
        self.addressed = True
        if not robot.was_typed:
            print(f"You:  {text}")
        return rest or robot.ask("Yes?", keep=True)

    def answer(self, text):
        robot = self.robot
        with robot.busy():
            robot.events.send("heard", text=text)
            robot.face.set("think")
            for feature in robot.features:
                if feature.handle(text):
                    break
        self.chat_until = time.monotonic() + self.settings.chat_window

    def turn(self):
        """One round: alerts first, then news, then the conversation."""
        robot = self.robot
        try:
            if robot.has_alerts():
                with robot.busy():
                    robot.give_alerts()
            if robot.has_news():
                with robot.busy():
                    robot.give_news()
            text = self.wait_for_words()
            if text:
                self.answer(text)
            self.server_ok = True
        except Quit:
            raise
        except Interrupted:
            pass                           # the next round gives the alert
        except BrainError as error:
            if self.server_ok:             # say it once, not at every noise
                print(f"\n{error}")
            self.server_ok = False
            if self.addressed:
                self.show_error()
            else:                          # only a noise: do not make faces at it
                self.rest(3)
        except RobotError as error:
            print(f"\n{error}")
            self.show_error()
        except Exception:                  # a mistake in a feature must not stop Maya
            traceback.print_exc()
            self.show_error()
        robot.face.show_face()
        if robot.face.current_mode() != "idle":
            robot.face.set("idle", robot.face.current_mood())

    def show_error(self):
        self.robot.face.show_face()
        self.robot.face.set("error")
        self.rest(3)

    def rest(self, seconds):
        try:
            self.robot.pause(seconds)
        except Quit:
            raise
        except Interrupted:
            pass                           # the next round gives the alert


def main():
    from .face import Face, card
    from .hardware.camera import Camera
    from .hardware.screen import Screen

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    os.makedirs(config.DATA, exist_ok=True)
    face = robot = None
    lock = open(os.path.join(config.DATA, "running"), "w")
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RobotError("Maya is already running in another window. Close that one first: "
                             "two programs on one screen make it flicker.") from None
        settings = config.load()
        brain = make_brain(settings)
        face = Face(Screen(settings.screen), settings.screen, settings.sleep_after)
        face.show_picture(card("Hello! I am", settings.name), 3)
        robot = Robot(settings, Events(), face, Camera(settings.camera), brain)
        load_features(robot)
        print(f"\n{settings.name} can do:", ", ".join(f.name for f in robot.features))
        try:
            print("Looking for the AI server ...")
            brain.check()
            print("The AI server answers.")
            robot.prepare_speech(["Yes?"])
        except BrainError as error:
            print(f"{error}\n{settings.name} keeps running and tries again when you talk.")
        print(HELP)
        print(f'Say "{settings.name}, how are you?"' if robot.hands_free else
              "Press Enter and talk.")
        Keyboard(robot)
        app = App(robot)
        while True:
            app.turn()
    except (Quit, KeyboardInterrupt):
        print("\nBye!")
    except RobotError as error:
        print(f"\n{error}")
        sys.exit(1)
    except ImportError as error:
        print(f"\nThe Python package {error.name} is missing. See README.md, part 2.")
        sys.exit(1)
    finally:
        if robot:
            for feature in reversed(robot.features):
                try:
                    feature.stop()
                except Exception:
                    traceback.print_exc()
            robot.camera.close()
        if face:
            face.close()
