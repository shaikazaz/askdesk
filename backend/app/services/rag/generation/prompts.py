"""Versioned prompt files (SPEC E2, D3) in app/services/rag/prompts/<name>_v<N>.txt.

A file has comment lines ("# ...") and two sections, "=== system ===" and "=== user ===".
Placeholders use $name (string.Template): values put into a template are never read as
placeholders again, so a "$" in a question or document is harmless.
The version string (e.g. "answer-v1") is saved with every answer (messages.prompt_version).
"""

import datetime as dt
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from string import Template
from zoneinfo import ZoneInfo

from app.providers.base import ChatMessage

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"
ANSWER_PROMPT_VERSION = "answer-v11"  # the default; Settings.ANSWER_PROMPT_VERSION picks one
REWRITE_PROMPT_VERSION = "rewrite-v2"  # 9C C5: keeps "tomorrow" etc. unchanged
NOT_FOUND = "NOT_FOUND"
KOLKATA = ZoneInfo("Asia/Kolkata")

_SECTION = re.compile(r"^=== (system|user) ===$", re.MULTILINE)
_VERSION = re.compile(r"^(?P<name>[a-z]+(?:-[a-z]+)*)-v(?P<n>\d+)$")


@dataclass(frozen=True)
class PromptTemplate:
    version: str
    system: Template
    user: Template

    def messages(self, **values: str) -> list[ChatMessage]:
        return [
            {"role": "system", "content": self.system.substitute(values)},
            {"role": "user", "content": self.user.substitute(values)},
        ]


def prompt_path(version: str) -> Path:
    match = _VERSION.fullmatch(version)
    if not match:
        raise ValueError(f"bad prompt version: {version!r}")
    return PROMPTS_DIR / f"{match['name'].replace('-', '_')}_v{match['n']}.txt"


@lru_cache
def load_prompt(version: str) -> PromptTemplate:
    raw = prompt_path(version).read_text(encoding="utf-8")
    parts = _SECTION.split(raw)
    # parts = [comments, "system", text, "user", text]
    if len(parts) != 5 or parts[1] != "system" or parts[3] != "user":
        raise ValueError(f"{version}: needs '=== system ===' then '=== user ===' sections")
    return PromptTemplate(
        version=version,
        system=Template(parts[2].strip("\n")),
        user=Template(parts[4].strip("\n")),
    )


def today_in_kolkata(now: dt.datetime | None = None) -> dt.date:
    now = now or dt.datetime.now(dt.UTC)
    return now.astimezone(KOLKATA).date()


def workspace_today(workspace, settings) -> dt.date:
    """9F Part 4: the demo answers as on DEMO_TODAY; colleges use the real date (Kolkata)."""
    if getattr(workspace, "is_demo", False) and settings.DEMO_TODAY is not None:
        return settings.DEMO_TODAY
    return today_in_kolkata()


def format_today(day: dt.date) -> str:
    return f"{day.isoformat()} ({day.strftime('%A')})"


def answer_messages(
    *,
    workspace_name: str,
    question: str,
    sources_text: str,
    today: dt.date,
    version: str = ANSWER_PROMPT_VERSION,
    notes: list[str] | None = None,
) -> list[ChatMessage]:
    """notes: lines for answer-v3+ ("tomorrow" = ..., "OD" means ...); older prompt versions
    have no $notes placeholder and ignore them."""
    return load_prompt(version).messages(
        workspace=workspace_name,
        today=format_today(today),
        notes=format_notes(notes or []),
        sources=sources_text,
        question=question,
    )


def format_notes(notes: list[str]) -> str:
    return "\n".join(f"- {n}" for n in notes) if notes else "- none"


def rewrite_messages(
    *, history: str, question: str, version: str = REWRITE_PROMPT_VERSION
) -> list[ChatMessage]:
    return load_prompt(version).messages(history=history, question=question)
