"""Checks that need no robot and no server: python3 -m unittest discover tests"""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from maya import app, config, face, robot, words
from maya.brain import BrainError, local
from maya.brain.local import LocalBrain
from maya.errors import Interrupted, RobotError
from maya.events import Events
from maya.features import camera, games
from maya.hardware import audio, pins, screen


class Words(unittest.TestCase):
    def test_numbers(self):
        for text, number in (("I say forty two!", 42), ("7", 7), ("maybe twenty-three", 23),
                             ("৪৫", 45), ("one hundred", 100), ("no idea", None)):
            self.assertEqual(words.number_in(text), number, text)

    def test_yes_no_stop(self):
        self.assertTrue(words.yes_or_no("Yes, please"))
        self.assertFalse(words.yes_or_no("no thanks"))
        self.assertIsNone(words.yes_or_no("banana"))
        self.assertTrue(words.wants_stop("please stop"))
        self.assertTrue(words.wants_stop("থামো"))
        self.assertFalse(words.wants_stop("a bus"))

    def test_sentences_are_the_same_in_a_stream(self):
        text = "Hi there! It costs 3.5 dollars. আমি মায়া। কেমন আছো? Bye"
        whole = list(words.sentences([text]))
        self.assertEqual(len(whole), 5)
        self.assertEqual(whole, list(words.sentences(text)))

    def test_thoughts_are_removed(self):
        for size in (1, 3, 50):
            text = "a<think>secret</think>b < c"
            parts = [text[i:i + size] for i in range(0, len(text), size)]
            self.assertEqual("".join(words.without_thoughts(parts)), "ab < c")

    def test_clean(self):
        self.assertEqual(words.clean("**Hi** 😄 [link](http://x)\n- one"), "Hi link one")


class Routing(unittest.TestCase):
    """Which feature takes which sentence."""

    def test_camera(self):
        for text, pattern in (("Take a photo.", camera.TAKE), ("Take a selfie with me", camera.TAKE),
                              ("Show my photos", camera.SHOW), ("Live view", camera.LIVE),
                              ("What do you see?", camera.LOOK), ("What you see?", camera.LOOK),
                              ("What's this?", camera.LOOK),
                              ("What am I holding?", camera.LOOK), ("ছবি তোলো", camera.TAKE)):
            self.assertTrue(words.matches(text, pattern), text)
        for text in ("How are you?", "Tell me about pictures", "What is this song called?",
                     "What is the capital of France?"):
            for pattern in (camera.TAKE, camera.SHOW, camera.LIVE, camera.LOOK):
                self.assertFalse(words.matches(text, pattern), text)

    def test_games(self):
        feature = games.Feature(None)
        for text in ("Let's play a game", "play the quiz", "I want to play rock paper scissors",
                     "start a treasure hunt", "Let's play guess the number"):
            self.assertTrue(feature.wants_game(text), text)
        for text in ("play some music", "play rock music", "who won the game yesterday", "I am tired"):
            self.assertFalse(feature.wants_game(text), text)
        for question, answers in games.QUESTIONS:
            self.assertTrue(feature.is_right(f"it is {answers[0]}", answers), question)

    def test_name(self):
        maya = app.App(SimpleNamespace(settings=config.load()))
        for text, result in (("Maya, take a photo.", (True, "take a photo.")),
                             ("Hey Mia, stop", (True, "stop")), ("Maya!", (True, "")), ("Himaya!", (True, "")),
                             ("I love macadamia", (False, "I love macadamia")),
                             ("How are you, Maya?", (True, "How are you,")),
                             ("মায়া কেমন আছো", (True, "কেমন আছো")), ("may I go", (False, "may I go"))):
            self.assertEqual(maya.without_name(text), result)


class Hardware(unittest.TestCase):
    def test_no_pin_is_used_twice(self):
        self.assertEqual(len(pins.all_pins()), len(set(pins.all_pins())))

    def test_changed_areas_rebuild_the_picture(self):
        old = np.zeros((240, 240, 3), np.uint8)
        new = old.copy()
        new[5:50, 20:60] = 200
        new[200, 239] = 9
        for top, bottom, left, right in screen.changed_areas(old, new):
            old[top:bottom, left:right] = new[top:bottom, left:right]
        self.assertTrue((old == new).all())

    def test_wav_round_trip(self):
        pcm = audio.tones([(440, 0.1)])
        self.assertEqual(audio.from_wav(audio.to_wav(pcm, 24000)), (pcm, 24000))


class Face(unittest.TestCase):
    def test_every_face_is_drawn(self):
        shown = []
        maya = face.Face(SimpleNamespace(show=shown.append, close=lambda: None),
                         SimpleNamespace(fps=60))
        for mode in face.MODES:
            for mood in face.MOODS:
                maya.set(mode, mood)
                maya.level = 0.8
                time.sleep(0.06)
        maya.close()
        self.assertGreater(len(shown), 30)
        self.assertEqual(shown[-1].shape, (240, 240, 3))


class Thinking(unittest.TestCase):
    """Runs against a tiny stand-in for the AI server."""

    def ask(self, thinking, *deltas):
        settings = config.load().local
        settings.thinking = thinking
        brain = LocalBrain(settings)
        lines = [b"data: " + json.dumps({"choices": [{"delta": d}]}).encode() for d in deltas]
        response = mock.MagicMock()
        response.__enter__.return_value = lines
        with mock.patch.object(brain, "_open", return_value=response) as opened:
            answer = "".join(brain.chat([{"role": "user", "content": "hi"}]))
        return answer, json.loads(opened.call_args.args[1])

    def test_thinking_is_off(self):
        answer, body = self.ask(False, {"content": "Hel"}, {"content": "lo"})
        self.assertEqual((answer, body["reasoning_effort"]), ("Hello", "none"))
        self.assertNotIn("reasoning_effort", self.ask(True, {"content": "Hi"})[1])

    def test_only_thoughts_are_explained(self):
        with self.assertRaisesRegex(BrainError, "only thought"):
            self.ask(False, {"reasoning": "hmm"})


class Finding(unittest.TestCase):
    def call(self, port):
        """Do what the server does, on this computer only."""
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as mouth:
            mouth.sendto(b"noise", ("127.0.0.1", local.BEACON_PORT))
            mouth.sendto(json.dumps({"maya_server": port}).encode(),
                         ("127.0.0.1", local.BEACON_PORT))

    def test_the_server_is_found_and_a_firewall_is_explained(self):
        with socket.create_server(("127.0.0.1", 0)) as server:
            port = server.getsockname()[1]
            brain = LocalBrain(config.load().local)
            threading.Timer(0.2, self.call, (port,)).start()
            self.assertEqual(brain._server(), f"http://127.0.0.1:{port}/v1")
        brain.url = ""
        threading.Timer(0.2, self.call, (port,)).start()       # now nobody listens there
        with self.assertRaisesRegex(BrainError, "allow_firewall"):
            brain._server()

    def test_the_picture_repairs_itself(self):
        sent = []
        maya = screen.Screen.__new__(screen.Screen)
        maya.shown, maya.repaired, maya.colours = np.zeros((240, 240, 3), np.uint8), 0, 0x21
        maya._command = lambda code, data=(): sent.append((code, tuple(data)))
        maya.dc, maya.spi = mock.Mock(), mock.Mock()
        for _ in range(30):
            maya.show(maya.shown)
        rows = {data[1] for code, data in sent if code == 0x2B}
        self.assertEqual(rows, set(range(0, 240, 8)))
        self.assertIn((0x3A, (0x55,)), sent)


class Settings(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "config.toml")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            return config.load(path)

    def test_files(self):
        self.assertEqual(self.load('\ufeffname = "Mini"').name, "Mini")
        self.assertEqual(self.load("[gas]\nlimit = 2.5").gas.limit, 2.5)
        for text in ('chat_window = "25"', "[screen]\nfps = true", "[local]\nurl = 5", "name = "):
            with self.assertRaises(RobotError):
                self.load(text)


class Alerts(unittest.TestCase):
    def setUp(self):
        brain = SimpleNamespace(voice_id="v", speech=mock.Mock(
            return_value=(audio.tones([(300, 0.1)]), 24000)))
        self.robot = robot.Robot(config.load(), Events(), mock.Mock(), None, brain)

    def test_an_alert_stops_slow_work(self):
        threading.Timer(0.1, self.robot.alert, ("Gas!",)).start()
        begin = time.monotonic()
        with self.assertRaises(Interrupted):
            self.robot.work(time.sleep, 2)
        self.assertLess(time.monotonic() - begin, 0.5)

    def test_old_typing_does_not_silence_an_alert(self):
        self.robot.typed.put("hello")
        self.robot.alert("Gas!")
        self.robot._play = mock.Mock()
        self.robot.say = mock.Mock()
        self.robot.give_alerts()
        self.assertTrue(self.robot.typed.empty())
        self.robot.say.assert_called_once()
        self.assertFalse(self.robot.has_alerts())

    def test_a_full_card_does_not_silence_her(self):
        with mock.patch.object(robot.os, "makedirs", side_effect=OSError("full")):
            self.assertEqual(self.robot._speech("Not saved yet", True)[1], 24000)

    def test_saved_speech_works_without_the_server(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(robot, "SPEECH_FOLDER", folder):
            first = self.robot._speech("Danger!", True)
            self.robot.brain.speech.side_effect = OSError("the PC is off")
            self.assertEqual(self.robot._speech("Danger!", True), first)


if __name__ == "__main__":
    unittest.main()
