"""Small text helpers for search queries (SPEC D5, D7): words that carry no meaning.

English stop words are already removed by Postgres (to_tsvector 'english'). Students also
type Hinglish (Hindi in Latin letters): "attendance kitna chahiye exam likhne ke liye?".
Its function words would count as words a chunk must match, so they are dropped too.
"""

import re

_HINGLISH = (
    "hai hain ho hota hoti hote tha thi the ka ki ke ko se mein me pe par aur ya "
    "toh to bhi nahi nahin na kya kab kaise kahan kaha kaun kon konsa kitna kitni kitne "
    "kyun kyon kyu liye lie wala wali wale tak sab kuch koi ek jo jab ab abhi phir "
    "chahiye chaiye sakta sakte sakti karna karne karo kare karein kar raha rahi rahe "
    "batao bata bataye bataiye mujhe mera meri mere hum hamara hamari humara aap apna "
    "apni tum tera"
)
HINGLISH_STOP_WORDS = frozenset(_HINGLISH.split())
_WORD = re.compile(r"[\w'-]+", re.UNICODE)


def content_words(text: str) -> list[str]:
    """Words of the question without Hinglish function words (order kept)."""
    return [w for w in _WORD.findall(text) if w.lower() not in HINGLISH_STOP_WORDS]


def without_hinglish_stop_words(text: str) -> str:
    return " ".join(content_words(text))


# 9F Part 3: words that only frame a question ("difference between OD and ML", "OD vs ML",
# "explain the meaning of OD") are in no circular, so a keyword search that needs every word
# found nothing. They are dropped from the keyword query only (the vector search keeps them).
FRAME_WORDS = frozenset(
    [
        "difference",
        "differences",
        "compare",
        "comparison",
        "versus",
        "vs",
        "explain",
        "explanation",
        "meaning",
    ]
)
_FRAME = re.compile(r"(?<![\w'-])(?:" + "|".join(sorted(FRAME_WORDS)) + r")\.?(?![\w'-])", re.I)


def without_frame_words(text: str) -> str:
    """The question without frame words; unchanged if nothing else would be left."""
    rest = re.sub(r"\s{2,}", " ", _FRAME.sub(" ", text)).strip()
    return rest if content_words(_FRAME.sub(" ", rest)) and rest else text
