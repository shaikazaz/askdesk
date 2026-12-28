"""The asker's language (SPEC D11): English, Hinglish (Hindi in Latin letters) or Telugu.

The answer prompt gets a note so the model answers the same way; citations and the facts
(dates, numbers, names) stay exactly as in the sources. Detection is a cheap rule, not a
model: Telugu script, or at least two common Hindi function words.
"""

import re

_TELUGU = re.compile("[ఀ-౿]")
_DEVANAGARI = re.compile("[ऀ-ॿ]")
# Hindi words that are not also English words ("to", "the", "me" are left out on purpose).
_MARKERS = (
    "hai hain kya kab kitna kitni kitne kaise kahan kaha kyun kyon kyu mein ka ki ke ko "
    "se pe nahi nahin chahiye chaiye liye tak aur hota hoti thi tha gaye gaya raha rahi "
    "batao bataiye mujhe mera meri aap apna apni kaun konsa wala wali sakte sakta karna "
    "chutti chhutti hoga hogi kal aaj abhi"
)
HINDI_MARKERS = frozenset(_MARKERS.split())
_WORDS = re.compile(r"[a-z]+")

NOTES = {
    "hinglish": (
        "The question is in Hinglish (Hindi written in English letters): write the answer "
        "in simple Hinglish, in English letters. Keep dates, numbers, names and [S#] markers "
        "exactly as in the sources."
    ),
    "hindi": (
        "The question is in Hindi: write the answer in Hindi. Keep dates, numbers, document "
        "names and [S#] markers exactly as in the sources."
    ),
    "te": (
        "The question is in Telugu: write the answer in Telugu. Keep dates, numbers, document "
        "names and [S#] markers exactly as in the sources."
    ),
}


def detect_language(question: str) -> str:
    """ "en" | "hinglish" | "hindi" | "te"."""
    if _TELUGU.search(question):
        return "te"
    if _DEVANAGARI.search(question):
        return "hindi"
    words = _WORDS.findall(question.lower())
    if sum(1 for w in words if w in HINDI_MARKERS) >= 2:
        return "hinglish"
    return "en"


def language_note(question: str) -> str | None:
    return NOTES.get(detect_language(question))
