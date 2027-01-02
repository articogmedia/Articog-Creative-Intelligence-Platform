"""Romanise Hindi (Devanagari) and Telugu speech text, and match brand names.

Whisper writes Hindi and Telugu speech in the native script, even when the
speaker says an English brand name. A brand written in English letters then
never matches the transcript, and the brand check fails wrongly. This module
writes the text in everyday Latin spelling (Hinglish style, no accent marks)
and compares names loosely enough to survive spelling differences such as
"paarul" / "Parul" or "aartikog" / "Articog".

The romanised text is a reading aid for reviewers. It is not a translation.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Sequence

_DEVANAGARI = (0x0900, 0x097F)
_TELUGU = (0x0C00, 0x0C7F)

# Consonants shared by both scripts, keyed by Devanagari then Telugu.
_CONSONANTS: dict[str, str] = {}
for _deva, _telu, _latin in (
    ("क", "క", "k"), ("ख", "ఖ", "kh"), ("ग", "గ", "g"), ("घ", "ఘ", "gh"), ("ङ", "ఙ", "ng"),
    ("च", "చ", "ch"), ("छ", "ఛ", "chh"), ("ज", "జ", "j"), ("झ", "ఝ", "jh"), ("ञ", "ఞ", "ny"),
    ("ट", "ట", "t"), ("ठ", "ఠ", "th"), ("ड", "డ", "d"), ("ढ", "ఢ", "dh"), ("ण", "ణ", "n"),
    ("त", "త", "t"), ("थ", "థ", "th"), ("द", "ద", "d"), ("ध", "ధ", "dh"), ("न", "న", "n"),
    ("प", "ప", "p"), ("फ", "ఫ", "ph"), ("ब", "బ", "b"), ("भ", "భ", "bh"), ("म", "మ", "m"),
    ("य", "య", "y"), ("र", "ర", "r"), ("ल", "ల", "l"), ("व", "వ", "v"),
    ("श", "శ", "sh"), ("ष", "ష", "sh"), ("स", "స", "s"), ("ह", "హ", "h"),
):
    _CONSONANTS[_deva] = _latin
    _CONSONANTS[_telu] = _latin
_CONSONANTS.update({"ळ": "l", "ళ": "l", "ఱ": "r", "ऱ": "r"})
# Devanagari letters with a nukta, in their precomposed forms.
_CONSONANTS.update({"क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f", "य़": "y"})
_NUKTA_FORMS = {"क": "q", "ख": "kh", "ग": "g", "ज": "z", "ड": "r", "ढ": "rh", "फ": "f", "य": "y"}

_INDEPENDENT_VOWELS: dict[str, str] = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri",
    "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e",
    "అ": "a", "ఆ": "aa", "ఇ": "i", "ఈ": "ee", "ఉ": "u", "ఊ": "oo", "ఋ": "ri",
    "ఎ": "e", "ఏ": "e", "ఐ": "ai", "ఒ": "o", "ఓ": "o", "ఔ": "au",
}
_VOWEL_SIGNS: dict[str, str] = {
    "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e",
    "ా": "aa", "ి": "i", "ీ": "ee", "ు": "u", "ూ": "oo", "ృ": "ri",
    "ె": "e", "ే": "e", "ై": "ai", "ొ": "o", "ో": "o", "ౌ": "au",
}
_VIRAMA = {"्", "్"}
_NUKTA = "़"
_NASAL = {"ं": "n", "ँ": "n", "ం": "m", "ఁ": "n"}
_VISARGA = {"ः": "h", "ః": "h"}
_DIGITS = {chr(0x0966 + i): str(i) for i in range(10)} | {chr(0x0C66 + i): str(i) for i in range(10)}
_PUNCTUATION = {"।": ".", "॥": "."}


def _script(char: str) -> str | None:
    code = ord(char)
    if _DEVANAGARI[0] <= code <= _DEVANAGARI[1]:
        return "devanagari"
    if _TELUGU[0] <= code <= _TELUGU[1]:
        return "telugu"
    return None


def has_indic_script(text: str) -> bool:
    return any(_script(char) for char in text)


def with_romanized(item: dict, text: str) -> dict:
    """Return `item` with a `romanized` copy of `text` when it uses Hindi or Telugu script."""

    updated = {key: value for key, value in item.items() if key != "romanized"}
    if has_indic_script(text):
        updated["romanized"] = romanize(text)
    return updated


def romanize(text: str) -> str:
    """Return `text` with Devanagari and Telugu written in Latin letters.

    Other characters, including English words, are kept as they are. Hindi
    drops the unspoken final "a" (कमल -> kamal); Telugu keeps it, because it is
    spoken (రామ -> rama).
    """

    if not has_indic_script(text):
        return text
    text = unicodedata.normalize("NFC", text)
    out: list[str] = []
    pending_vowel: str | None = None  # inherent "a" waiting to be written
    pending_script: str | None = None

    def flush(at_word_end: bool) -> None:
        nonlocal pending_vowel, pending_script
        if pending_vowel is not None:
            if not (at_word_end and pending_script == "devanagari"):
                out.append(pending_vowel)
            pending_vowel = None
            pending_script = None

    index = 0
    while index < len(text):
        char = text[index]
        script = _script(char)
        next_char = text[index + 1] if index + 1 < len(text) else ""
        if char in _CONSONANTS or (char in _NUKTA_FORMS and next_char == _NUKTA):
            flush(at_word_end=False)
            if next_char == _NUKTA and char in _NUKTA_FORMS:
                out.append(_NUKTA_FORMS[char])
                index += 1
            else:
                out.append(_CONSONANTS[char])
            pending_vowel = "a"
            pending_script = script
        elif char in _VOWEL_SIGNS:
            pending_vowel = None
            out.append(_VOWEL_SIGNS[char])
        elif char in _VIRAMA:
            pending_vowel = None
        elif char in _NASAL:
            flush(at_word_end=False)
            out.append(_NASAL[char])
        elif char in _VISARGA:
            flush(at_word_end=False)
            out.append(_VISARGA[char])
        elif char in _INDEPENDENT_VOWELS:
            flush(at_word_end=False)
            out.append(_INDEPENDENT_VOWELS[char])
        elif char == _NUKTA:
            pass
        elif char in _DIGITS:
            flush(at_word_end=True)
            out.append(_DIGITS[char])
        elif char in _PUNCTUATION:
            flush(at_word_end=True)
            out.append(_PUNCTUATION[char])
        elif script is not None:
            flush(at_word_end=False)  # unknown letter in a known script: skip it
        else:
            flush(at_word_end=not char.isalnum())
            out.append(char)
        index += 1
    flush(at_word_end=True)
    return "".join(out)


_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_VOWELS = set("aeiou")


def _normal_spelling(token: str) -> str:
    token = romanize(token).casefold()
    token = unicodedata.normalize("NFKD", token)
    token = "".join(char for char in token if not unicodedata.combining(char))
    for old, new in (
        ("ck", "k"), ("q", "k"), ("w", "v"), ("ph", "f"), ("z", "j"),
        ("ee", "i"), ("ii", "i"), ("oo", "u"), ("uu", "u"), ("aa", "a"), ("y", "i"),
    ):
        token = token.replace(old, new)
    token = re.sub(r"c(?!h)", "k", token)
    token = re.sub(r"(.)\1+", r"\1", token)  # double letters: "parull" -> "parul"
    if len(token) > 3 and token[-1] in "au":
        token = token[:-1]  # Telugu and Hindi speakers often add a final vowel
    return token


def _skeleton(token: str) -> str:
    return "".join(char for char in token if char not in _VOWELS and char != "h")


def _token_equal(spoken: str, name: str) -> bool:
    if spoken == name:
        return True
    # Vowels drift most between scripts. Only trust a consonant-only match for
    # names with four or more consonants, where accidental matches are rare.
    name_skeleton = _skeleton(name)
    same_start = spoken[:1] == name[:1] or (spoken[:1] in _VOWELS and name[:1] in _VOWELS)
    return len(name_skeleton) >= 4 and _skeleton(spoken) == name_skeleton and same_start


def tokens_match(text: str, names: Sequence[str]) -> bool:
    """True when any of `names` appears in `text` as whole words, in any script."""

    words = [_normal_spelling(word) for word in _WORD.findall(romanize(text))]
    words = [word for word in words if word]
    if not words:
        return False
    for name in names:
        target = [_normal_spelling(word) for word in _WORD.findall(romanize(name))]
        target = [word for word in target if word]
        if not target or len(target) > len(words):
            continue
        for start in range(len(words) - len(target) + 1):
            if all(_token_equal(words[start + offset], target[offset]) for offset in range(len(target))):
                return True
    return False
