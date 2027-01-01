"""Personal-data warning (SPEC B7): phone numbers, emails and the workspace's roll-number
pattern. Findings block publishing until a staff member confirms the document is fine.

Only counts and masked samples are stored ("98******10"), never the full values: the
warning must not become a second copy of the personal data.
"""

import re
from collections.abc import Iterable
from typing import Any

from app.core.logging import get_logger

log = get_logger("app.services.rag.preprocessing.pii")

# Indian mobile numbers: optional +91, then 10 digits starting with 6-9. Only ONE space or
# hyphen is allowed after +91 and ONE in the middle (98765 43210). Numbers separated by
# spaces are never joined: a calendar row "Mon 6 13 20 27 3 10 17" is not a phone number.
PHONE = re.compile(r"(?<![\w+])(?:\+91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\w)")
EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
MAX_SAMPLES = 5
MAX_PATTERN_LENGTH = 200
KINDS = ("phone", "email", "roll_number")


def mask(kind: str, value: str) -> str:
    if kind == "email":
        name, _, domain = value.partition("@")
        return f"{name[:1]}***@{domain}"
    compact = re.sub(r"[\s-]", "", value)
    if len(compact) <= 4:
        return "*" * len(compact)
    return compact[:2] + "*" * (len(compact) - 4) + compact[-2:]


def compile_roll_pattern(pattern: object) -> re.Pattern[str] | None:
    """The admin's roll-number regex from workspace settings, or None if unset or invalid."""
    if not isinstance(pattern, str) or not pattern.strip():
        return None
    if len(pattern) > MAX_PATTERN_LENGTH:
        log.warning("roll_number_pattern_too_long")
        return None
    try:
        return re.compile(pattern)
    except re.error:
        log.warning("roll_number_pattern_invalid")
        return None


def workspace_roll_pattern(workspace: Any) -> re.Pattern[str] | None:
    """The roll-number regex of a workspace (its settings), or None."""
    return compile_roll_pattern(
        (getattr(workspace, "settings", None) or {}).get("roll_number_pattern")
    )


def find_personal_data(
    texts: Iterable[tuple[int | None, str]], roll_pattern: re.Pattern[str] | None = None
) -> dict[str, Any] | None:
    """{"counts": {...}, "samples": [{"kind", "page", "masked"}]} or None if nothing found.

    texts: (page, text) pairs. Each value is counted once per place it appears.
    """
    patterns: list[tuple[str, re.Pattern[str]]] = [("email", EMAIL), ("phone", PHONE)]
    if roll_pattern is not None:
        patterns.append(("roll_number", roll_pattern))
    counts = dict.fromkeys(KINDS, 0)
    samples: list[dict[str, Any]] = []
    for page, text in texts:
        # Spans already counted: the digits inside an email are not also a phone number.
        taken: list[tuple[int, int]] = []
        for kind, pattern in patterns:
            for match in pattern.finditer(text):
                start, end = match.span()
                if end == start or any(s < end and start < e for s, e in taken):
                    continue
                taken.append((start, end))
                counts[kind] += 1
                if len(samples) < MAX_SAMPLES:
                    samples.append(
                        {"kind": kind, "page": page, "masked": mask(kind, match.group())}
                    )
    if not any(counts.values()):
        return None
    return {"counts": counts, "samples": samples}


def mask_personal_data(text: str, roll_pattern: re.Pattern[str] | None = None) -> str:
    """The text with every email, phone number and roll number masked like the logs and the
    B7 warning ("a***@student.example.edu", "98******10"). Used for exported files (SPEC G3), the
    staff Insights screen, and every question before it is stored or sent to an LLM (SPEC I4)."""
    patterns: list[tuple[str, re.Pattern[str]]] = [("email", EMAIL), ("phone", PHONE)]
    if roll_pattern is not None:
        patterns.append(("roll_number", roll_pattern))
    for kind, pattern in patterns:
        text = pattern.sub(
            lambda m, kind=kind: mask(kind, m.group()) if m.group() else m.group(), text
        )
    return text


_MASKED_TOKEN = re.compile(r"[^\s,;:?!]*\*{2,}[^\s,;:?!]*")


def without_masked(text: str) -> str:
    """The text without masked values ("AP*****03", "a***@x.in"): for SEARCH only. A
    masked roll number or phone number never matches a document and only adds noise."""
    return " ".join(_MASKED_TOKEN.sub(" ", text).split())
