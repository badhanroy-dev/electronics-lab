"""Free conversation with memory. It answers everything the other features do not want."""
import collections
import json
import os
import time

from .. import words
from ..config import DATA
from . import BaseFeature

MEMORY_FILE = os.path.join(DATA, "memory.json")
MOST_FACTS = 40


class Feature(BaseFeature):
    name = "talking"
    last = True

    def start(self):
        self.history = collections.deque(maxlen=12)    # messages: 6 questions, 6 answers
        self.facts = []
        try:
            with open(MEMORY_FILE, encoding="utf-8") as f:
                self.facts = [str(fact) for fact in json.load(f)][-MOST_FACTS:]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            print(f"I cannot read {MEMORY_FILE}. I start with an empty memory.")
        # Remember photos and other things that happened outside of this feature.
        self.robot.events.on("photo_taken", lambda path: self.note("I took a photo."))
        self.robot.events.on("alert", lambda text: self.note(f"I gave an alarm: {text}"))

    def note(self, text):
        if self.history and self.history[-1]["role"] == "assistant":
            last = self.history[-1]
            self.history[-1] = {**last, "content": f"{last['content']} ({text})"}

    def save(self):
        with open(MEMORY_FILE + ".new", "w", encoding="utf-8") as f:
            json.dump(self.facts, f, ensure_ascii=False, indent=1)
        os.replace(MEMORY_FILE + ".new", MEMORY_FILE)

    def handle(self, text):
        if words.matches(text, r"^(please )?forget (everything|all)\b|^সব ভুলে যাও"):
            answer = self.robot.ask("Shall I really forget everything about you?", keep=True)
            if answer and words.yes_or_no(answer):
                self.facts, _ = [], self.history.clear()
                self.save()
                self.robot.say("Okay. My memory is empty now.", "sad", keep=True)
            else:
                self.robot.say("Good, I keep my memories!", "love", keep=True)
            return True

        if words.matches(text, r"^(please )?remember\b|^মনে রাখ"):
            self.facts = [*self.facts, text][-MOST_FACTS:]
            self.save()                    # the AI model then confirms it in its own words

        question = {"role": "user", "content": text}
        reply = self.robot.say(self.robot.brain.chat(
            [{"role": "system", "content": self.prompt()}, *self.history, question]))
        if reply:
            self.history += [question, {"role": "assistant", "content": reply}]
        else:
            self.robot.say("Hmm, I have no answer to that.", keep=True)
        return True

    def prompt(self):
        settings = self.robot.settings
        lines = [f"Your name is {settings.name}.", settings.personality.strip()]
        if self.facts:
            lines.append("The user asked you to remember:\n- " + "\n- ".join(self.facts))
        # What changes often comes last: the AI server need not read the start again.
        lines += [fact for fact in (f.context() for f in self.robot.features) if fact]
        lines.append(time.strftime("It is %A, %d %B %Y, %H:%M."))
        return "\n".join(lines)
