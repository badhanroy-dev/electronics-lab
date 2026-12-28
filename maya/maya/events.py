"""Lets features tell each other what happened without knowing each other.

Events used so far:
  busy_started / busy_ended   Maya is talking, listening or playing. Patrol should stand still.
  heard (text)                something the user said to Maya
  photo_taken (path)          a new photo was saved
  alert (text)                an alarm was raised
"""
import threading
import traceback


class Events:
    def __init__(self):
        self._lock = threading.Lock()
        self._listeners = {}

    def on(self, name, function):
        with self._lock:
            self._listeners.setdefault(name, []).append(function)

    def send(self, name, **data):
        with self._lock:
            listeners = list(self._listeners.get(name, ()))
        for function in listeners:
            try:
                function(**data)
            except Exception:
                print(f"Problem in a listener for '{name}':")
                traceback.print_exc()
