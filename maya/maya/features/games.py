"""Four games: guess the number, quiz, rock paper scissors, treasure hunt.

A new game is one method here plus one line in GAMES.
"""
import random

from .. import words
from ..brain import BrainError
from ..errors import RobotError
from ..face import card
from ..hardware.camera import to_jpeg
from . import BaseFeature

PLAY = r"\b(play|start)\b|\bgames?\b|খেল|গেম"
GAMES = [                                  # words that choose the game, and its method
    (r"\bnumbers?\b|\bguess\b|সংখ্যা", "guess_number"),
    (r"\bquiz\b|\btrivia\b|কুইজ", "quiz"),
    (r"\brock paper\b|\bpaper scissors?\b", "rock_paper_scissors"),
    (r"\btreasure\b|\bhunt\b|\bfind (something|things)\b", "treasure_hunt"),
]
START_ALONE = r"^(lets |let s )?(quiz|quiz me|treasure hunt|guess (the |a )?number|rock paper scissors?)$"

QUESTIONS = [                              # question, right answers
    ("What planet do we live on?", ["earth"]),
    ("Which planet is called the red planet?", ["mars"]),
    ("Which is the biggest planet in our solar system?", ["jupiter"]),
    ("How many legs does a spider have?", [8]),
    ("How many days are there in a leap year?", [366, "three hundred and sixty six",
                                                "three hundred sixty six"]),
    ("What is the capital of Bangladesh?", ["dhaka", "dacca"]),
    ("What is the capital of Japan?", ["tokyo"]),
    ("What is the capital of France?", ["paris"]),
    ("Which animal is the tallest in the world?", ["giraffe", "giraffes"]),
    ("Which is the biggest animal in the world?", ["blue whale", "whale", "blue whales"]),
    ("Which animal is the fastest on land?", ["cheetah", "cheetahs"]),
    ("Which big bird cannot fly, but runs very fast?", ["ostrich", "ostriches", "emu"]),
    ("What do bees make?", ["honey"]),
    ("Which colour do you get from blue and yellow?", ["green"]),
    ("Which colour do you get from red and white?", ["pink"]),
    ("How many colours does a rainbow have?", [7]),
    ("How many sides does a triangle have?", [3]),
    ("How many minutes are in one hour?", [60]),
    ("What is seven times eight?", [56]),
    ("What is nine times six?", [54]),
    ("Which is the largest ocean on Earth?", ["pacific", "pacific ocean"]),
    ("Which gas do we need to breathe?", ["oxygen"]),
    ("What is frozen water called?", ["ice"]),
    ("Which part of the body pumps the blood?", ["heart"]),
    ("Which computer part shows the picture?", ["screen", "monitor", "display"]),
    ("Which part of a robot makes it move, a motor or a microphone?", ["motor", "motors"]),
    ("Which season comes after winter?", ["spring"]),
    ("Which metal do magnets pull best?", ["iron", "steel"]),
]
HANDS = ("rock", "paper", "scissors")
TREASURES = ["something red", "something blue", "something green", "a cup", "a book", "a pen",
             "a shoe", "a spoon", "a bottle", "a phone", "a bag", "a key"]
PRAISE = ["Yes! Well done!", "Correct! You are great!", "Right! Awesome!"]


class Stopped(Exception):
    """The player wants to stop, or went away."""


class Feature(BaseFeature):
    name = "games"

    def context(self):
        return ("You can play games. The user can say: let's play guess the number, quiz, "
                "rock paper scissors, or treasure hunt.")

    def handle(self, text):
        if words.matches(text, START_ALONE):
            game = self.choose(text)
        elif not self.wants_game(text):
            return False
        else:
            game = self.choose(text)
        if game is None:
            answer = self.robot.ask("Yay, a game! Guess the number, quiz, rock paper scissors, "
                                    "or treasure hunt?", 12, keep=True)
            game = self.choose(answer or "")
            if game is None:
                self.robot.say("Okay, maybe later.", keep=True)
                return True
        try:
            getattr(self, game)()
        except Stopped:
            self.robot.say("Okay, we stop here. That was fun!", "happy", keep=True)
        finally:
            self.robot.face.show_face()
        return True

    @staticmethod
    def choose(text):
        return next((name for pattern, name in GAMES if words.matches(text, pattern)), None)

    def wants_game(self, text):
        """"Let's play a game", but not "play music" or "who won the game yesterday"."""
        if not words.matches(text, PLAY):
            return False
        if self.choose(text):
            return True
        return bool(words.matches(text, r"\b(play|start|want) (with me|(a |some |another )?games?)\b"
                                        r"|^(lets |let s )?(play|games?)$|খেল|গেম"))

    # -- helpers --
    def question(self, text, wait=15, keep=False):
        """Ask, and ask once more if nobody answers."""
        answer = self.robot.ask(text, wait, keep)
        if not answer:
            answer = self.robot.ask("I did not hear you. Please say it again.", wait, keep=True)
        if not answer or words.wants_stop(answer):
            raise Stopped
        return answer

    def look(self, question):
        """Ask the AI about the camera picture. Return its short answer in small letters."""
        robot = self.robot
        picture = robot.work(robot.camera.frame)
        robot.face.show_picture(picture)
        try:
            jpeg = to_jpeg(picture)
            answer = robot.work(lambda: "".join(robot.brain.chat(
                [{"role": "user", "content": question}], jpeg)))
        finally:
            robot.face.show_face()
        print(f"      (the camera says: {answer.strip()[:60]})")
        return words.normal(answer)

    # -- the games --
    def guess_number(self):
        robot, number, low, high = self.robot, random.randint(1, 50), 1, 50
        text = "I think of a number from 1 to 50. What is your guess?"
        for tries in range(1, 13):
            guess = None
            while guess is None:
                guess = words.number_in(self.question(
                    text, keep="between" not in text))
                text = "Please say a number."
            robot.face.show_picture(card("Your guess", str(guess)), 1.5)
            if guess == number:
                robot.say(f"Yes, {number}! You found it in {tries} "
                          f"{'try' if tries == 1 else 'tries'}!", "excited")
                return
            if guess < number:
                low = max(low, guess + 1)
                text = "Higher!" if tries % 3 else f"Higher! It is between {low} and {high}."
            else:
                high = min(high, guess - 1)
                text = "Lower!" if tries % 3 else f"Lower! It is between {low} and {high}."
        robot.say(f"Oh, that was hard. My number was {number}.", "wink")

    def quiz(self):
        robot, points = self.robot, 0
        robot.say("Quiz time! I have five questions for you.", "excited", keep=True)
        for i, (question, answers) in enumerate(random.sample(QUESTIONS, 5), 1):
            robot.face.show_picture(card("Question", str(i)), 1.5)
            answer = self.question(question, keep=True)
            if self.is_right(answer, answers):
                points += 1
                robot.say(random.choice(PRAISE), "excited", keep=True)
            else:
                robot.say(f"Not quite. The answer is {answers[0]}.", "sad", keep=True)
        robot.face.show_picture(card("Your points", f"{points}/5"), 4)
        robot.say(f"You have {points} of 5 points. "
                  + ("Perfect! You are a genius!" if points == 5 else
                     "Great job!" if points >= 3 else "Let's try again soon!"),
                  "love" if points >= 3 else "wink", keep=True)

    @staticmethod
    def is_right(answer, answers):
        number = words.number_in(answer)
        return any(number == right if isinstance(right, int) else words.says(answer, right)
                   for right in answers)

    def rock_paper_scissors(self):
        robot, mine, yours = self.robot, 0, 0
        robot.say("Rock, paper, scissors! Hold your hand in front of my camera. "
                  "Three rounds!", "excited", keep=True)
        for _ in range(3):
            choice = random.choice(HANDS)  # chosen before she looks, so she cannot cheat
            robot.say("Rock! Paper! Scissors! Show!", keep=True)
            hand = self.see_hand()
            if hand is None:
                hand = self.hand_in(self.question("I could not see it. What did you show?",
                                                  keep=True))
            if hand is None:
                robot.say("Hmm, that is no hand I know. Next round!", keep=True)
                continue
            robot.face.show_picture(card("I have", choice), 3)
            text = f"You have {hand}, I have {choice}. "
            result = (HANDS.index(hand) - HANDS.index(choice)) % 3
            if result == 0:
                robot.say(text + "A draw!", "surprised", keep=True)
            elif result == 1:
                yours += 1
                robot.say(text + "You win!", "excited", keep=True)
            else:
                mine += 1
                robot.say(text + "I win!", "wink", keep=True)
        robot.face.show_picture(card("You : me", f"{yours} : {mine}"), 4)
        robot.say("You are the winner! Congratulations!" if yours > mine else
                  "I am the winner! Good game!" if mine > yours else
                  "Nobody wins. We are equally good!", "love", keep=True)

    @staticmethod
    def hand_in(text):
        found = [hand for hand in HANDS
                 if words.says(text, hand, hand.rstrip("s"))]
        return found[0] if len(found) == 1 else None

    def see_hand(self):
        try:
            return self.hand_in(self.look(
                "This is a game of rock paper scissors. Look at the hand in the picture. "
                "A closed fist is rock. A flat open hand is paper. Two stretched fingers are "
                "scissors. Answer with one word: rock, paper, scissors or none."))
        except BrainError:
            raise
        except RobotError as error:        # no camera: the game goes on by voice
            print(f"\n{error}")
            return None

    def treasure_hunt(self):
        robot, points = self.robot, 0
        try:
            robot.work(robot.camera.frame)
        except RobotError as error:
            print(f"\n{error}")
            robot.say("I need my camera for this game, and it is not working.", "sad", keep=True)
            return
        robot.say("Treasure hunt! I name a thing, you find it and show it to my camera.",
                  "excited", keep=True)
        for treasure in random.sample(TREASURES, 3):
            text = f"Find {treasure}! Say ready when you have it."
            for attempt in range(2):
                answer = self.question(text, 45, keep=True)
                if words.says(answer, "skip", "next"):
                    break
                seen = self.look(f"Does somebody show or hold {treasure} in this picture? "
                                 "Answer with one word: yes or no.")
                if words.yes_or_no(seen):
                    points += 1
                    robot.say(random.choice(PRAISE), "excited", keep=True)
                    break
                text = f"I cannot see {treasure}. Hold it closer and say ready."
                if attempt:
                    robot.say("I still cannot see it. Let's take the next one.", "sad", keep=True)
        robot.face.show_picture(card("Treasures", f"{points}/3"), 4)
        robot.say(f"The hunt is over. You found {points} of 3 treasures!", "love", keep=True)
