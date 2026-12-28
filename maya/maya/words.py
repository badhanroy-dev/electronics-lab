"""Small helpers for text: English and Bangla."""
import re
import unicodedata

SPLIT = re.compile(r"[\s,.!?;:\"'()\[\]।…“”‘’-]+")
SENTENCE_END = re.compile(r"(?<=[.!?।…])[\"')]?\s+|\n+")
FIRST_PAUSE = re.compile(r"(?<=[,;:])\s+")
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF"
                   "\uFE0F\u20E3]")
BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

UNITS = {word: i for i, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {word: 10 * i for i, word in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}

MOOD_SIGNS = [
    ("love", "❤ 💕 💖 💗 😍 🥰 😘", "love you|love it|my heart|so sweet|ভালোবাসি"),
    ("sad", "😢 😭 😞 😔 🥺", "sorry|sad|unfortunately|oh no|দুঃখিত|মন খারাপ"),
    ("wink", "😉 😜 😏", "secret|just kidding|joke|মজা করছি"),
    ("surprised", "😮 😲 😱 🤯", "wow|really\\?|amazing|incredible|বাহ|সত্যি"),
    ("excited", "🎉 🥳 😄 😁 😆 🤩 ✨", "yay|hooray|great|awesome|fun|congratulations|haha|দারুণ|চমৎকার"),
]


def normal(text):
    """Lower case, and one single way to write each Bangla letter."""
    return unicodedata.normalize("NFC", text).lower()


def words(text):
    return [word for word in SPLIT.split(normal(text)) if word]


def says(text, *phrases):
    """True if one of these words or phrases is in the text, as whole words."""
    line = f" {' '.join(words(text))} "
    return any(f" {' '.join(words(phrase))} " in line for phrase in phrases)


def matches(text, pattern):
    """Search a regular expression in the plain words of the text."""
    return re.search(normal(pattern), " ".join(words(text)))


def number_in(text):
    """The first whole number in the text, as digits or English words, or None."""
    found = words(text.translate(BANGLA_DIGITS))
    for i, word in enumerate(found):
        digits = re.fullmatch(r"\d{1,9}", word)
        if digits:
            return int(word)
        if word in TENS:
            following = UNITS.get(found[i + 1], 0) if i + 1 < len(found) else 0
            return TENS[word] + (following if following < 10 else 0)
        if word in UNITS:
            return UNITS[word] * (100 if found[i + 1:i + 2] == ["hundred"] else 1)
        if word == "hundred":
            return 100
    return None


def yes_or_no(text):
    """True, False, or None if it is neither."""
    if says(text, "no", "nope", "nah", "not", "don't", "না"):
        return False
    if says(text, "yes", "yeah", "yep", "yup", "sure", "okay", "ok", "of course", "হ্যাঁ", "হ্যা",
            "জি", "ঠিক আছে"):
        return True
    return None


def wants_stop(text):
    """The user wants to end this game or this view."""
    return bool(says(text, "stop", "quit", "exit", "enough", "থামো", "থাম", "বন্ধ")
                or matches(text, r"\b(end|finish) (the |this )?game|i give up|no more"))


def mood_of(text):
    low = normal(text)
    for mood, signs, _ in MOOD_SIGNS:
        if any(sign in text for sign in signs.split()):
            return mood
    for mood, _, pattern in MOOD_SIGNS:
        if re.search(rf"(?<!\w)(?:{normal(pattern)})(?!\w)", low):
            return mood
    return "happy"


def clean(text):
    """Only what can be read aloud: no emoji, no markdown."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)      # links
    text = re.sub(r"^\s*(?:[-*#>]+|\d+[.)])\s+", "", text, flags=re.M)
    text = re.sub(r"[*_`#~]+", "", EMOJI.sub("", text))
    return re.sub(r"\s+", " ", text).strip()


def without_thoughts(pieces):
    """Drop <think> ... </think> from a stream, also when a tag is cut in two."""
    kept, thinking = "", False
    for piece in pieces:
        kept += piece
        while kept:
            tag = "</think>" if thinking else "<think>"
            place = kept.find(tag)
            if place >= 0:
                if not thinking and place:
                    yield kept[:place]
                kept, thinking = kept[place + len(tag):], not thinking
                continue
            cut = next((n for n in range(min(len(tag) - 1, len(kept)), 0, -1)
                        if tag.startswith(kept[-n:])), 0)
            if not thinking and len(kept) > cut:
                yield kept[:len(kept) - cut]
            kept = kept[len(kept) - cut:] if cut else ""
            break
    if kept and not thinking:
        yield kept


def sentences(pieces):
    """Turn a stream of text into sentences, each as soon as it is complete."""
    waiting, first = "", True
    for piece in pieces:
        waiting += piece
        while True:
            found = SENTENCE_END.search(waiting)
            if not found and first:        # start to speak sooner: stop at a comma
                found = FIRST_PAUSE.search(waiting, 30)
            if not found:
                break
            sentence, waiting = waiting[:found.start()], waiting[found.end():]
            if clean(sentence):
                first = False
                yield sentence
    if clean(waiting):
        yield waiting
