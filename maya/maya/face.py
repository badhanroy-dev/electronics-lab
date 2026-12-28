"""Maya's animated face.

Nothing jumps: every part has a target, and glides to it a little in each picture.
Any thread may call set(), look() or show_picture(). One background thread draws.
"""
import functools
import math
import random
import threading
import time
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .hardware.screen import SIZE

BIG = SIZE * 2                             # drawn twice as large, then shrunk: smooth edges
INK = (62, 44, 72)
WHITE = (255, 255, 255)
PINK = (255, 150, 175)
RED = (255, 92, 128)
MODES = ("idle", "listen", "think", "speak", "alarm", "error")
MOODS = ("happy", "love", "excited", "surprised", "sad", "wink")
BACKGROUNDS = {"idle": (255, 226, 233), "speak": (255, 226, 233), "listen": (207, 243, 228),
               "think": (228, 220, 255), "sleep": (190, 200, 240), "alarm": (255, 150, 140),
               "error": (255, 214, 196)}

# Closed mouths as 41 points each, so that one shape can melt into another.
_T = np.linspace(-1, 1, 41)
MOUTHS = {
    "cat": np.stack([42 * _T, 17 * np.sqrt(1 - (2 * np.abs(_T) - 1) ** 2) - 5], 1),
    "smile": np.stack([42 * _T, 18 * (1 - _T ** 2) - 6], 1),
    "sad": np.stack([32 * _T, -16 * (1 - _T ** 2) + 10], 1),
    "small": np.stack([9 * _T, 0 * _T], 1),
    "wavy": np.stack([46 * _T, 8 * np.sin(2.5 * np.pi * _T)], 1),
}


def ease(value, target, step, speed):
    """Move value towards target. The same speed at any number of pictures per second."""
    return value + (target - value) * (1 - math.exp(-speed * step))


def mix(a, b, part):
    return tuple(int(x + (y - x) * part) for x, y in zip(a, b))


def heart(draw, x, y, size, colour):
    points = []
    for step in range(24):
        t = step * math.pi / 12
        points.append((x + size * math.sin(t) ** 3,
                       y - size * (13 * math.cos(t) - 5 * math.cos(2 * t)
                                   - 2 * math.cos(3 * t) - math.cos(4 * t)) / 16))
    draw.polygon(points, fill=colour)


def sparkle(draw, x, y, size, colour):
    draw.polygon([(x + (size if i % 2 == 0 else size * 0.32) * math.sin(i * math.pi / 4),
                   y - (size if i % 2 == 0 else size * 0.32) * math.cos(i * math.pi / 4))
                  for i in range(8)], fill=colour)


def line(draw, points, width, colour=INK):
    """A thick line with round ends."""
    points = [(float(x), float(y)) for x, y in points]
    draw.line(points, fill=colour, width=width, joint="curve")
    for x, y in (points[0], points[-1]):
        r = width / 2
        draw.ellipse((x - r, y - r, x + r, y + r), fill=colour)


@functools.lru_cache(maxsize=24)
def background(colour):
    image = Image.new("RGB", (BIG, BIG), colour)
    draw = ImageDraw.Draw(image)
    draw.ellipse((-60, -10, 540, 510), fill=mix(colour, WHITE, 0.4))
    return image


def draw_eye(draw, x, y, s):
    side = -1 if x < SIZE else 1
    opened = max(0.0, s.open_left if side < 0 else s.open_right)
    if s.eyes == "joy" and opened > 0.15:
        t = np.linspace(-1, 1, 13)
        rise = 26 * min(1, opened)
        line(draw, np.stack([x + 36 * t, y + 12 - rise * (1 - t ** 2)], 1), 12)
        return
    if opened < 0.12:                      # closed: a soft downward curve
        t = np.linspace(-1, 1, 13)
        line(draw, np.stack([x + 36 * t, y + 4 + 12 * (1 - t ** 2)], 1), 11)
        return
    if s.eyes == "love":
        size = 46 * (0.4 + 0.6 * opened) * (1 + 0.06 * math.sin(s.time * 7))
        heart(draw, x, y, size, RED)
        draw.ellipse((x - 26, y - 26, x - 10, y - 12), fill=(255, 200, 214))
        return
    if s.eyes == "dizzy":
        for sign in (-1, 1):
            line(draw, ((x - 24, y - 24 * sign), (x + 24, y + 24 * sign)), 12)
        return
    w, h = 42 + 4 * max(0, opened - 1) * 5, 50 * opened
    for dx, dy, ex, ey in ((0.97, 0.3, 20, 10), (0.8, 0.6, 18, 18)):    # eyelashes
        draw.line((x + side * w * dx, y - h * dy,
                   x + side * (w * dx + ex), y - h * dy - ey), fill=INK, width=8)
    draw.ellipse((x - w, y - h, x + w, y + h), fill=INK)
    if opened > 0.35:                      # the shine
        k = min(1.0, opened)
        lx, ly = x + s.look_x * 11, y + s.look_y * 12 * k
        draw.ellipse((lx - 26, ly + 4 * k, lx + 26, ly + 36 * k), fill=(112, 84, 140))
        draw.ellipse((lx - 28, ly - 36 * k, lx + 2, ly - 4 * k), fill=WHITE)
        draw.ellipse((lx + 10, ly + 8 * k, lx + 25, ly + 23 * k), fill=WHITE)


def draw_mouth(draw, y, s):
    points = s.mouth + (240, y)
    if s.mouth_open < 0.06:
        line(draw, points, 10)
        return
    # Open: the lower lip drops away from the upper lip.
    amount = s.mouth_open
    width = 26 + 14 * amount
    t = np.linspace(-1, 1, 25)
    top = np.stack([240 + width * t, y - 8 - 4 * np.sqrt(1 - t ** 2)], 1)
    bottom = np.stack([240 + width * t, y - 8 + 66 * amount * np.sqrt(1 - t ** 2)], 1)
    shape = np.concatenate([top, bottom[::-1]])
    draw.polygon([(float(a), float(b)) for a, b in shape], fill=INK)
    line(draw, top, 8)
    line(draw, bottom, 8)
    if amount > 0.4:                       # tongue
        low = y - 8 + 66 * amount
        w, h = width * 0.55, 30 * (amount - 0.3)
        draw.ellipse((240 - w, low - h - 6, 240 + w, low - 5), fill=(255, 122, 145))


def draw_extras(draw, s):
    now, size = s.time, s.extra_size
    if size < 0.15:
        return
    if s.extra == "waves":                 # your voice: the bars get taller
        for i, x in enumerate((168, 204, 240, 276, 312)):
            wobble = 0.75 + 0.25 * math.sin(now * 9 + i * 1.7)
            h = (8 + 42 * s.level * (0.45, 0.8, 1, 0.8, 0.45)[i] * wobble) * size
            draw.rounded_rectangle((x - 9, 412 - h, x + 9, 412 + h), radius=int(min(9, h)),
                                   fill=(64, 180, 140))
    elif s.extra == "dots":
        for i in range(3):
            y = 402 - 16 * max(0, math.sin(now * 5 - i * 0.9))
            r = 13 * size
            draw.ellipse((196 + 44 * i - r, y - r, 196 + 44 * i + r, y + r), fill=(140, 112, 214))
    elif s.extra == "hearts":
        for i, x in enumerate((56, 424, 108, 380)):
            rise = (now * 0.45 + i * 0.27) % 1
            heart(draw, x + 8 * math.sin(now * 3 + i), 190 - 150 * rise,
                  22 * size * math.sin(math.pi * rise), RED)
    elif s.extra == "sparkles":
        for i, (x, y) in enumerate(((58, 100), (424, 88), (420, 392), (62, 400))):
            sparkle(draw, x, y, 26 * size * (0.6 + 0.4 * math.sin(now * 5 + i * 1.6)),
                    (255, 190, 70))
    elif s.extra == "zzz":
        for i in range(3):
            rise = (now * 0.3 + i / 3) % 1
            x, y = 330 + 90 * rise, 130 - 100 * rise
            r = (8 + 14 * rise) * size * min(1, 4 * (1 - rise))
            draw.line((x, y, x + r, y, x, y + r, x + r, y + r), fill=(92, 104, 176), width=6)
    elif s.extra == "sweat":
        y = 92 + 14 * ((now * 0.6) % 1)
        r = 20 * size
        draw.polygon(((420, y), (420 - r, y + 2 * r), (420 + r, y + 2 * r)), fill=(108, 186, 244))
        draw.ellipse((420 - r, y + r, 420 + r, y + 3 * r), fill=(108, 186, 244))
    elif s.extra == "alarm":
        glow = 0.5 + 0.5 * math.sin(now * 8)
        for x in (52, 428):
            r = (26 + 10 * glow) * size
            draw.ellipse((x - r, 70 - r, x + r, 70 + r), fill=mix((190, 20, 30), (255, 240, 90), glow))


def draw_face(s):
    """The whole face as a 240 x 240 x 3 array."""
    colour = tuple(int(c) // 4 * 4 for c in s.colour)
    image = background(colour).copy()
    draw = ImageDraw.Draw(image)
    y = round(s.bob)
    for x in (138, 342):
        draw_eye(draw, x, 206 + y, s)
    for x in (74, 406):
        draw.ellipse((x - 38, 262 + y, x + 38, 308 + y), fill=PINK)
        for i in (-14, 2, 18):
            draw.line((x + i, 276 + y, x + i - 8, 294 + y), fill=(255, 205, 216), width=5)
    draw_mouth(draw, 318 + y, s)
    for side in (-1, 1):                   # her hair bow
        draw.polygon(((240, 56), (240 + 62 * side, 22), (240 + 62 * side, 92)), fill=RED)
        draw.ellipse((240 + 62 * side - 15, 20, 240 + 62 * side + 15, 94), fill=RED)
    draw.ellipse((222, 38, 258, 76), fill=(255, 140, 166))
    draw_extras(draw, s)
    return np.asarray(image.reduce(2))


def card(title, big="", colour="idle"):
    """A picture with words, for games and the start screen."""
    image = Image.new("RGB", (SIZE, SIZE), BACKGROUNDS.get(colour, colour))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((14, 40, 226, 200), radius=32, fill=WHITE)
    for x, y, size in ((40, 22, 12), (200, 22, 14), (120, 219, 13)):
        heart(draw, x, y, size, RED)
    rows = [(title, 78 if big else 120, 24, INK)] + ([(big, 145, 64, RED)] if big else [])
    for text, y, size, ink in rows:
        while True:
            try:
                font = ImageFont.truetype("DejaVuSans-Bold.ttf", size)
            except OSError:
                font = ImageFont.load_default()
                break
            if draw.textlength(text, font=font) < 190 or size <= 10:
                break
            size -= 2
        left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
        draw.text((120 - (left + right) / 2, y - (top + bottom) / 2), text, font=font, fill=ink)
    return image


def fit(image):
    """Cut the middle square of a picture and make it fill the screen."""
    side = min(image.size)
    left, top = (image.width - side) // 2, (image.height - side) // 2
    return image.convert("RGB").crop((left, top, left + side, top + side)).resize((SIZE, SIZE))


# What each mood looks like: eyes, closed mouth, extra
MOOD_LOOKS = {"happy": ("open", "cat", ""), "love": ("love", "smile", "hearts"),
              "excited": ("joy", "smile", "sparkles"), "surprised": ("open", "small", "sparkles"),
              "sad": ("open", "sad", "sweat"), "wink": ("open", "smile", "sparkles")}


class Face:
    def __init__(self, screen, settings, sleep_after=60):
        self.screen = screen
        self.fps = max(5, min(60, settings.fps))
        self.sleep_after = sleep_after
        self.measured_fps = 0.0
        self.level = 0.0                   # loudness of you or her, 0 to 1. Set it often.
        self._mode, self._mood = "idle", "happy"
        self._since = time.monotonic()
        self._gaze = None
        self._picture = None               # (240 x 240 array, end time or None)
        self._lock = threading.Lock()
        self._running = True
        now = time.monotonic()
        self._next_blink, self._blink_until = now + 2, 0.0
        self._next_glance, self._glance = now + 3, (0.0, 0.0)
        self.state = SimpleNamespace(
            time=0.0, colour=np.array(BACKGROUNDS["idle"], float), eyes="open",
            open_left=1.0, open_right=1.0, look_x=0.0, look_y=0.0,
            mouth=MOUTHS["cat"].copy(), mouth_open=0.0, extra="", extra_size=0.0,
            level=0.0, bob=0.0)
        self._thread = threading.Thread(target=self._animate, daemon=True)
        self._thread.start()

    # -- what features may call --
    def set(self, mode, mood="happy"):
        """mode: one of MODES. mood: one of MOODS, for idle and speak."""
        with self._lock:
            if mode != self._mode:
                self.level = 0.0
            if (mode, mood) != (self._mode, self._mood) or mode != "idle":
                self._since = time.monotonic()
            self._mode, self._mood = mode, mood

    def current_mode(self):
        return self._mode

    def current_mood(self):
        return self._mood

    def wake(self):
        """Somebody is here: start counting to sleep again."""
        with self._lock:
            self._since = time.monotonic()

    def look(self, x=None, y=0.0):
        """Look somewhere, -1 to 1 (left/right, up/down). look() returns to normal."""
        with self._lock:
            self._gaze = None if x is None else (max(-1, min(1, x)), max(-1, min(1, y)))

    def show_picture(self, image, seconds=None):
        """Show a PIL picture instead of the face, for ever or for some seconds."""
        array = np.asarray(fit(image))
        with self._lock:
            self._picture = (array, None if seconds is None else time.monotonic() + seconds)

    def show_face(self):
        with self._lock:
            self._picture = None

    def close(self):
        self._running = False
        self._thread.join(timeout=3)
        self.screen.close()

    # -- the drawing thread --
    def _animate(self):
        last, count, counted = time.monotonic(), 0, time.monotonic()
        problems = 0
        while self._running:
            now = time.monotonic()
            step, last = min(0.1, now - last), now
            try:
                with self._lock:
                    if self._picture and self._picture[1] and now > self._picture[1]:
                        self._picture = None
                    picture = self._picture[0] if self._picture else None
                self._move(now, step)
                self.screen.show(picture if picture is not None else draw_face(self.state))
                problems = 0
            except Exception as error:
                problems += 1
                if problems == 3:
                    print(f"\nThe face stopped: {type(error).__name__}: {error}")
                    return
            count += 1
            if now - counted >= 2:
                self.measured_fps, count, counted = count / (now - counted), 0, now
            time.sleep(max(0.002, 1 / self.fps - (time.monotonic() - now)))

    def _move(self, now, step):
        """Glide every part one step towards where it should be."""
        s = self.state
        with self._lock:
            mode, mood, gaze, age = self._mode, self._mood, self._gaze, now - self._since
            level = self.level
        s.time = now % 1000
        asleep = mode == "idle" and age > self.sleep_after
        if mode == "idle" and age > 4:
            mood = "happy"                 # a mood fades after a few seconds
        eyes, mouth, extra = MOOD_LOOKS.get(mood, MOOD_LOOKS["happy"])
        opened, look = (1.15 if mood == "surprised" else 1.0), gaze or (0, 0)

        if mode == "listen":
            eyes, mouth, extra = "open", "small", "waves"
        elif mode == "think":
            eyes, mouth, extra = "open", "cat", "dots"
            look = (0.8 * math.sin(now * 1.5), -0.9)
        elif mode == "alarm":
            eyes, mouth, extra, opened = "open", "wavy", "alarm", 1.15
        elif mode == "error":
            eyes, mouth, extra = "dizzy", "wavy", "sweat"
        elif asleep:
            eyes, mouth, extra, opened = "open", "small", "zzz", 0.0
        elif mode == "idle" and gaze is None:
            if now > self._next_glance:    # look around a little
                self._glance = random.choice(((0, 0), (0, 0), (0.9, 0.1), (-0.9, 0.1), (0.4, -0.6)))
                self._next_glance = now + random.uniform(1.2, 4)
            look = self._glance

        # Blink. Eyes of another kind also change behind a blink, never in the open.
        if now > self._next_blink:
            self._blink_until = now + 0.09
            self._next_blink = now + random.uniform(2, 5.5)
        if eyes != s.eyes:
            if max(s.open_left, s.open_right) < 0.2:
                s.eyes = eyes
            else:
                opened = 0.0
        elif now < self._blink_until and eyes == "open":
            opened = 0.0
        speed = 32 if opened < s.open_right else 18
        wink = mood == "wink" and mode in ("idle", "speak") and age < 1.2
        s.open_left = ease(s.open_left, 0.0 if wink else opened, step, speed)
        s.open_right = ease(s.open_right, opened, step, speed)

        s.look_x = ease(s.look_x, look[0], step, 12)
        s.look_y = ease(s.look_y, look[1], step, 12)
        s.level = ease(s.level, level, step, 25)
        talking = min(1.0, level * 1.15) if mode == "speak" and level > 0.1 else 0.0
        if mode == "alarm" and level > 0.1:
            talking = 0.45 * level
        s.mouth_open = ease(s.mouth_open, talking, step, 28)
        s.mouth = s.mouth + (MOUTHS[mouth] - s.mouth) * (1 - math.exp(-14 * step))
        s.colour = ease(s.colour, np.array(BACKGROUNDS["sleep" if asleep else mode], float),
                        step, 9)
        if np.abs(s.colour - BACKGROUNDS["sleep" if asleep else mode]).max() < 3:
            s.colour = np.array(BACKGROUNDS["sleep" if asleep else mode], float)
        if extra != s.extra:               # the old extra shrinks away, then the new one grows
            s.extra_size = ease(s.extra_size, 0.0, step, 22)
            if s.extra_size < 0.15:
                s.extra, s.extra_size = extra, 0.0
        else:
            s.extra_size = ease(s.extra_size, 1.0 if extra else 0.0, step, 10)
        s.bob = 3 * math.sin(now * (1.2 if asleep else 2.2))    # breathing
