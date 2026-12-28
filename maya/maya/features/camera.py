"""Photos, a live view on the screen, and answers about what the camera sees."""
import os
import threading
import time

from PIL import Image

from .. import words
from ..config import DATA
from ..errors import RobotError
from ..face import card
from ..hardware.camera import to_jpeg
from . import BaseFeature

PHOTOS = os.path.join(DATA, "photos")

TAKE = (r"\b(take|click|capture|snap|shoot|make) .*\b(photos?|pictures?|pics?|selfies?)\b"
        r"|^(photo|picture|selfie)$|ছবি তোল")
SHOW = (r"\b(show|see|open) (me )?(my|the|our|last|latest)( last| latest)? (photos?|pictures?|pics?)\b"
        r"|আমার ছবি দেখা")
LIVE = (r"\b(live view|be a mirror|mirror mode|open (the |your )?camera"
        r"|show (me )?(the |your )?camera)\b|ক্যামেরা (চালু|খোল)")
LOOK = (r"\bwhat (do |can |did |are )?you (see|seeing)\b|\bcan you see\b|\blook at (this|that|me|my|the)\b"
        r"|\bwhat(s| s| is) (this|that|in front of you|in my hands?)$"
        r"|\bwhat am i (holding|wearing|doing)\b|\bhow do i look\b|\bread (this|that|it)\b"
        r"|\bdescribe (this|that|what you see|the (room|picture|scene))\b"
        r"|\bhow many (fingers|people)\b|\buse your (camera|eyes)\b"
        r"|(কী|কি) দেখ|(এটা|এটি) (কী|কি)$")


class Feature(BaseFeature):
    name = "camera"

    def context(self):
        return ("You have a camera. The user can say: take a photo, what do you see, "
                "live view, show my photos.")

    def handle(self, text):
        if words.matches(text, TAKE):
            self.guard(self.take_photo)
        elif words.matches(text, SHOW):
            self.show_photos()
        elif words.matches(text, LIVE):
            self.guard(self.live_view)
        elif words.matches(text, LOOK):
            self.guard(self.describe, text)
        else:
            return False
        return True

    def guard(self, action, *args):
        """Explain a camera problem in words, not only in the terminal."""
        from ..brain import BrainError
        try:
            action(*args)
        except BrainError:
            raise
        except RobotError as error:
            print(f"\n{error}")
            self.robot.say("Sorry, my camera is not working.", "sad", keep=True)
        finally:
            self.robot.face.show_face()

    def take_photo(self):
        robot = self.robot
        robot.work(robot.camera.frame)     # opens the camera, so that the photo is quick
        if robot.settings.camera.countdown:
            robot.say("Smile!", "excited", keep=True)
            for number in "321":
                robot.face.show_picture(card("Smile!", number))
                robot.pause(0.8)
        photo = robot.work(robot.camera.photo)
        os.makedirs(PHOTOS, exist_ok=True)
        path = os.path.join(PHOTOS, time.strftime("maya-%Y%m%d-%H%M%S.jpg"))
        robot.work(lambda: photo.save(path, quality=92))
        print(f"Photo saved: {path}")
        robot.face.show_picture(photo, 5)
        robot.events.send("photo_taken", path=path)
        robot.say("Got it! What a nice photo.", "love", keep=True)
        robot.pause(2)

    def show_photos(self):
        robot = self.robot
        try:
            names = sorted(n for n in os.listdir(PHOTOS) if n.endswith(".jpg"))
        except FileNotFoundError:
            names = []
        if not names:
            robot.say("I have no photos yet. Say, take a photo!", keep=True)
            return
        robot.say("Here are my newest photos.", "excited", keep=True)
        for name in reversed(names[-5:]):
            try:
                with Image.open(os.path.join(PHOTOS, name)) as photo:
                    photo.draft("RGB", (480, 480))     # reads large photos faster
                    robot.face.show_picture(photo, 4)
            except OSError:
                continue
            robot.pause(3)

    def live_view(self):
        robot = self.robot
        robot.work(robot.camera.frame)
        robot.say("Say stop to close the camera.", keep=True)
        running, problems = threading.Event(), []
        running.set()

        def show():
            try:
                while running.is_set():
                    robot.face.show_picture(robot.camera.frame(), 2)
                    time.sleep(0.05)
            except RobotError as error:
                problems.append(error)

        thread = threading.Thread(target=show, daemon=True)
        thread.start()
        order, end = None, time.monotonic() + 60
        try:
            while time.monotonic() < end and not problems:
                order = robot.hear(max(1, end - time.monotonic()))
                if order is not None and (order == "" or words.wants_stop(order)
                                          or words.matches(order, TAKE)
                                          or words.matches(order, LOOK)):
                    break
        finally:
            running.clear()
            thread.join(timeout=3)
            robot.face.show_face()
        if problems:
            raise problems[0]
        if order and words.matches(order, TAKE):
            self.take_photo()
        elif order and words.matches(order, LOOK):
            self.describe(order)

    def describe(self, question):
        robot = self.robot
        picture = robot.work(robot.camera.frame)
        robot.face.show_picture(picture, 2)
        robot.say(robot.brain.chat([
            {"role": "system", "content":
                f"Your name is {robot.settings.name}. {robot.settings.personality.strip()}\n"
                "The picture is what your own camera sees at this moment. "
                "Say only what you really see. If you are not sure, say so."},
            {"role": "user", "content": question}], to_jpeg(picture)))
