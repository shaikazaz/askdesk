"""9E E1: one helpdesk for every branch.

- The workspace lists its programmes (CSE, ECE, ...), years (1-4) and levels (UG/PG) in
  workspaces.settings["profile_options"]; admins edit them.
- A user's profile (users.profile): programme, year and level, all optional, plus "asked" so
  the chat asks only once.
- A document's "applies to" (documents.applies_to): programmes, years, levels; empty means
  everyone.

Search never hides a document because of the branch: documents for the asker's branch (or
for everyone) are only moved ahead of other branches' documents, and the answer says who a
rule is for.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

DEFAULT_YEARS = [1, 2, 3, 4]
DEFAULT_LEVELS = ["UG", "PG"]
MAX_PROGRAMMES = 40
_PROGRAMME = re.compile(r"^[A-Za-z][A-Za-z0-9&.\- ]{0,29}$")


@dataclass(frozen=True)
class ProfileOptions:
    programmes: list[str] = field(default_factory=list)
    years: list[int] = field(default_factory=lambda: list(DEFAULT_YEARS))
    levels: list[str] = field(default_factory=lambda: list(DEFAULT_LEVELS))


@dataclass(frozen=True)
class Profile:
    programme: str | None = None
    year: int | None = None
    level: str | None = None
    asked: bool = False

    @property
    def empty(self) -> bool:
        return self.programme is None and self.year is None and self.level is None


@dataclass(frozen=True)
class AppliesTo:
    programmes: list[str] = field(default_factory=list)
    years: list[int] = field(default_factory=list)
    levels: list[str] = field(default_factory=list)

    @property
    def everyone(self) -> bool:
        return not (self.programmes or self.years or self.levels)

    def as_dict(self) -> dict[str, list]:
        return {"programmes": self.programmes, "years": self.years, "levels": self.levels}


def clean_programmes(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    seen: list[str] = []
    for v in values:
        if isinstance(v, str) and _PROGRAMME.match(v.strip()) and v.strip() not in seen:
            seen.append(v.strip())
    return seen[:MAX_PROGRAMMES]


def _ints(values: Any, allowed: range = range(1, 7)) -> list[int]:
    if not isinstance(values, list):
        return []
    return sorted(
        {v for v in values if isinstance(v, int) and not isinstance(v, bool) and v in allowed}
    )


def _levels(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    return [v for v in DEFAULT_LEVELS if v in values]


def options_of(workspace_settings: dict | None) -> ProfileOptions:
    """Bad values in a hand-edited setting are dropped, so they can never break a page."""
    raw = (workspace_settings or {}).get("profile_options")
    if not isinstance(raw, dict):
        return ProfileOptions()
    return ProfileOptions(
        programmes=clean_programmes(raw.get("programmes")),
        years=_ints(raw.get("years")) or list(DEFAULT_YEARS),
        levels=_levels(raw.get("levels")) or list(DEFAULT_LEVELS),
    )


def profile_of(raw: dict | None) -> Profile:
    raw = raw if isinstance(raw, dict) else {}
    programme = raw.get("programme") if isinstance(raw.get("programme"), str) else None
    year = raw.get("year")
    year = year if isinstance(year, int) and not isinstance(year, bool) else None
    level = raw.get("level") if raw.get("level") in DEFAULT_LEVELS else None
    return Profile(programme, year, level, bool(raw.get("asked")))


def applies_of(raw: dict | None) -> AppliesTo:
    raw = raw if isinstance(raw, dict) else {}
    return AppliesTo(
        programmes=clean_programmes(raw.get("programmes")),
        years=_ints(raw.get("years")),
        levels=_levels(raw.get("levels")),
    )


def ordinal(year: int) -> str:
    return {1: "1st", 2: "2nd", 3: "3rd"}.get(year, f"{year}th")


def applies_label(applies: AppliesTo) -> str | None:
    """ "For ECE and EEE, 2nd year" or None when it applies to everyone."""
    if applies.everyone:
        return None
    parts = []
    if applies.programmes:
        parts.append(" and ".join(applies.programmes))
    if applies.levels:
        parts.append(" and ".join(applies.levels))
    if applies.years:
        parts.append(" and ".join(ordinal(y) for y in applies.years) + " year")
    return "For " + ", ".join(parts)


def listed(words) -> str:
    """ "A", "A and B", "A, B and C"."""
    *rest, last = words
    return f"{', '.join(rest)} and {last}" if rest else last


def audience(applies: AppliesTo) -> str:
    """ "ECE students" / "2nd year students": who a branch-specific rule is for."""
    who = []
    if applies.programmes:
        who.append(listed(applies.programmes))
    if applies.years:
        who.append(listed([ordinal(y) for y in applies.years]) + " year")
    if applies.levels:
        who.append(listed(applies.levels))
    return " ".join(who) + " students"


def fit(applies: AppliesTo, profile: Profile) -> Literal["match", "everyone", "unknown", "other"]:
    """How a document fits the asker: written for them, for everyone, can't tell (the
    profile lacks that part), or for someone else."""
    if applies.everyone:
        return "everyone"
    checks = [
        (applies.programmes, profile.programme),
        (applies.years, profile.year),
        (applies.levels, profile.level),
    ]
    unknown = False
    for allowed, mine in checks:
        if not allowed:
            continue
        if mine is None:
            unknown = True
        elif mine not in allowed:
            return "other"
    return "unknown" if unknown else "match"


RANK = {"match": 0, "everyone": 1, "unknown": 1, "other": 2}

# 9G G-E1: never hide a rule for another branch (D54: "boost and label, never hide"). Before,
# every other-branch chunk went after every other chunk and the context kept only 8, so with
# 8+ general chunks a relevant rule for another branch never reached the answer. Now the best
# other-branch hits get the last RESERVE slots of the context, unless a top hit is written for
# the asker's branch. (A bounded boost, then reserved slots for every question, were tried
# first: with the asker's own ECE rule present, the ME version next to it made the small local
# model mix the branches up on the demo rows dev-113/114, 2 of 2 runs each.)
RESERVE = 2


def ranked_by_fit[T](
    hits: list[T], fit_of: Callable[[T], str], top_n: int = 8, reserve: int = RESERVE
) -> list[T]:
    """hits in the search's order (best first): the asker's branch first, then everyone (and
    unknown), then other branches; the best `reserve` other-branch hits are moved up to end
    the first `top_n` places, so they always reach the context."""
    fits = [fit_of(h) for h in hits]
    order = sorted(range(len(hits)), key=lambda i: (RANK[fits[i]], i))
    if "match" in fits[:top_n]:
        # the asker has a rule of their own among the top hits: other branches' versions of
        # it go last, as before (shown next to it, they confused the small model)
        return [hits[i] for i in order]
    others = [i for i in order if fits[i] == "other"][:reserve]
    if not others:
        return [hits[i] for i in order]
    rest = [i for i in order if i not in others]
    head = rest[: max(0, top_n - len(others))]
    return [hits[i] for i in head + others + rest[len(head) :]]


# Programme codes that are also everyday words ("tell ME", "IT is"): only in capitals.
_EVERYDAY = {
    "me",
    "it",
    "is",
    "am",
    "as",
    "be",
    "do",
    "go",
    "in",
    "on",
    "or",
    "so",
    "to",
    "up",
    "us",
    "we",
    "an",
    "at",
}


def programme_in_question(question: str, options: ProfileOptions) -> str | None:
    """ "for ECE", "ece wale", "Civil": the branch named in the question itself."""
    for programme in options.programmes:
        everyday = programme.lower() in _EVERYDAY
        text = question if everyday else question.lower()
        name = programme.upper() if everyday else programme.lower()
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", text):
            return programme
    return None


def with_question(profile: Profile, question: str, options: ProfileOptions) -> Profile:
    named = programme_in_question(question, options)
    if named is None or named == profile.programme:
        return profile
    return Profile(named, profile.year, profile.level, profile.asked)


def profile_note(profile: Profile) -> str | None:
    """A line for the LLM's notes (no prompt change): who is asking."""
    if profile.empty:
        return None
    who = [p for p in (profile.programme, profile.level) if p]
    if profile.year:
        who.append(f"{ordinal(profile.year)} year")
    return (
        f"The student asking is in {' '.join(who)}. A source marked 'for ...' applies only to "
        "those students; say who a rule is for."
    )


# --- checking what people send (the API turns ValueError into 422) ---------------------------


def check_profile(raw: dict, options: ProfileOptions) -> dict:
    """Validates programme / year / level against the workspace's lists; None clears."""
    out: dict = {}
    if "programme" in raw:
        p = raw["programme"]
        if p is not None and (not isinstance(p, str) or p not in options.programmes):
            raise ValueError(
                "programme: choose one of " + ", ".join(options.programmes or ["(none set)"])
            )
        out["programme"] = p
    if "year" in raw:
        y = raw["year"]
        if y is not None and (
            isinstance(y, bool) or not isinstance(y, int) or y not in options.years
        ):
            raise ValueError("year: choose one of " + ", ".join(map(str, options.years)))
        out["year"] = y
    if "level" in raw:
        lv = raw["level"]
        if lv is not None and lv not in options.levels:
            raise ValueError("level: choose one of " + ", ".join(options.levels))
        out["level"] = lv
    return out


def for_everyone_is_empty(applies: AppliesTo, options: ProfileOptions) -> AppliesTo:
    """D84: every branch ticked means the same as none ticked: everyone. Kept as empty, so an
    answer does not end with "Source 1 is for CSE, ECE, EEE ... 4th year students"."""

    def narrow(chosen: list, every: list) -> list:
        return [] if every and set(chosen) >= set(every) else chosen

    return AppliesTo(
        programmes=narrow(applies.programmes, options.programmes),
        years=narrow(applies.years, options.years),
        levels=narrow(applies.levels, options.levels),
    )


def check_applies(raw: dict, options: ProfileOptions) -> AppliesTo:
    if not isinstance(raw, dict):
        raise ValueError("applies_to: must be an object with programmes, years and levels")
    programmes = raw.get("programmes") or []
    years = raw.get("years") or []
    levels = raw.get("levels") or []
    if not all(isinstance(p, str) and p in options.programmes for p in programmes):
        raise ValueError(
            "applies_to.programmes: choose from " + ", ".join(options.programmes or ["(none set)"])
        )
    if not all(
        isinstance(y, int) and not isinstance(y, bool) and y in options.years for y in years
    ):
        raise ValueError("applies_to.years: choose from " + ", ".join(map(str, options.years)))
    if not all(lv in options.levels for lv in levels):
        raise ValueError("applies_to.levels: choose from " + ", ".join(options.levels))
    return for_everyone_is_empty(
        AppliesTo(
            programmes=[p for p in options.programmes if p in programmes],
            years=sorted(set(years)),
            levels=[lv for lv in options.levels if lv in levels],
        ),
        options,
    )


def check_options(programmes: Any, years: Any, levels: Any) -> ProfileOptions:
    if programmes is not None:
        cleaned = clean_programmes(programmes)
        if not isinstance(programmes, list) or len(cleaned) != len(programmes):
            raise ValueError(
                "programmes: short names of letters, digits, spaces, '&', '.', '-' (up to 30)"
            )
    if years is not None and (
        not isinstance(years, list) or _ints(years) != sorted(set(years)) or not years
    ):
        raise ValueError("years: whole numbers from 1 to 6")
    if levels is not None and (
        not isinstance(levels, list)
        or not levels
        or _levels(levels) != [v for v in DEFAULT_LEVELS if v in levels]
        or len(set(levels)) != len(_levels(levels))
    ):
        raise ValueError("levels: UG and/or PG")
    return ProfileOptions(
        programmes=clean_programmes(programmes) if programmes is not None else [],
        years=_ints(years) if years is not None else list(DEFAULT_YEARS),
        levels=_levels(levels) if levels is not None else list(DEFAULT_LEVELS),
    )
