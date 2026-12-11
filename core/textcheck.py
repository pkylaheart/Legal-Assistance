"""Text checks for questions and complaints.

Ported from the prototype's script (Proposed.dc.html: junkWord, isGibberish, isRude, BAD_WORDS).
Plain Python with no Django imports, so the same rules run on the server.
"""
import re

BAD_WORDS = [
    "fuck", "fck", "fuk", "shit", "bitch", "asshole", "bastard", "dick", "cunt", "motherfucker",
    "putang", "putangina", "puta", "tangina", "tang ina", "gago", "gaga", "tarantado", "ulol", "ulul",
    "bobo", "tanga", "leche", "pakyu", "pakshet", "punyeta", "hayop ka", "kupal", "inutil", "bwisit",
    "buwisit", "yawa", "pisti", "lintik",
]

RUDE_MSG = "Please keep it respectful. Your request was not sent."
JUNK_TITLE_MSG = "Your question does not look like real words. Please write it in a short sentence."
JUNK_DETAILS_MSG = "Your details do not look like real words. Please describe what happened in at least a few words."

_KEYBOARD_MASH = re.compile(
    r"(asdf|sdfg|dfgh|fghj|ghjk|hjkl|qwer|wert|erty|rtyu|zxcv|xcvb|cvbn|vbnm|jkjk|fdfg|gdfg|dgdf)"
)
_RUDE_PATTERN = re.compile(
    r"\bf[\W_]*[u*@]?[\W_]*c[\W_]*k|\bsh[\W_]*[i1!*][\W_]*t\b|\bb[\W_]*[i1!*][\W_]*tch", re.I
)


def junk_word(word):
    x = re.sub(r"[^a-z]", "", word.lower())
    if len(x) < 4:
        return False
    return (
        not re.search(r"[aeiouy]", x)
        or bool(re.search(r"[^aeiouy]{5,}", x))
        or bool(re.search(r"(.)\1{3,}", x))
        or bool(_KEYBOARD_MASH.search(x))
    )


def is_gibberish(text, min_words=1):
    words = (text or "").split()
    if len(words) < (min_words or 1):
        return True
    long_words = [w for w in words if len(re.sub(r"[^a-z]", "", w, flags=re.I)) >= 4]
    bad = [w for w in long_words if junk_word(w)]
    return bool(bad) and (
        len(bad) / max(len(long_words), 1) >= 0.25
        or len(words) <= 2
        or any(len(w) >= 10 and junk_word(w) for w in long_words)
    )


def is_rude(text):
    text = text or ""
    spaced = " " + re.sub(r"\s+", " ", re.sub(r"[^a-z\s]", " ", text.lower())) + " "
    squash = re.sub(r"[^a-z]", "", text.lower())
    if _RUDE_PATTERN.search(text):
        return True
    for w in BAD_WORDS:
        if (" " + w + " ") in spaced or (len(w) >= 5 and w.replace(" ", "") in squash):
            return True
    return False
