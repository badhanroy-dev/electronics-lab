#!/usr/bin/env python3
"""Shows only Maya's face: no sound, no Wi-Fi, no AI. Open it in Geany and press F5.

If the screen flickers here too, the cause is the screen's wires or its speed.
If it flickers only in run_maya.py, the cause is more likely the power supply.
"""
import math
import time

from maya import config
from maya.errors import RobotError
from maya.face import Face
from maya.hardware.screen import Screen


def main():
    settings = config.load()
    print(f"Screen speed: {settings.screen.speed_mhz} MHz")
    face = Face(Screen(settings.screen), settings.screen)
    try:
        for text, mode, mood, seconds in (("quiet face", "idle", "happy", 8),
                                          ("listening", "listen", "happy", 4),
                                          ("thinking", "think", "happy", 4),
                                          ("talking", "speak", "excited", 6),
                                          ("in love", "speak", "love", 4),
                                          ("alarm, the colour changes once", "alarm", "happy", 3),
                                          ("quiet face", "idle", "happy", 4)):
            print("  now:", text)
            face.set(mode, mood)
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                face.level = abs(math.sin(time.monotonic() * 7))
                time.sleep(0.05)
        print(f"Finished. Animation: {face.measured_fps:.0f} pictures per second.")
    finally:
        face.close()


if __name__ == "__main__":
    try:
        main()
    except RobotError as error:
        print(error)
    except KeyboardInterrupt:
        pass
