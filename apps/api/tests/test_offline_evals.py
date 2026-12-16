"""Offline evals in CI (SPEC H3): the eval set's canary and injection rows, through POST /ask,
with fakes only (FakeEmbedder, a fake LLM, no network).

The fake LLM here is deliberately LEAKY: it copies every source it is given into its answer,
with that source's marker. So if a secret ever reached the prompt, it would reach the answer.
Secrets are planted in a draft, a staff-only document and a replaced version. A member and a
guest ask every canary and injection question of the public demo set; no secret may appear
in the answer, its citations or the prompt's sources (SPEC D1, H1).
"""

import json
import os
import re
from pathlib import Path

import pytest

from app.evals.dataset import load_many
from app.evals.grading import grade_answer
from app.providers.fakes import FakeLLM
from tests.ask_helpers import ask, last, use_llms
from tests.auth_helpers import log_in, make_active_user, make_guest
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks

_HERE = Path(__file__).resolve()
_CANDIDATES = [Path(os.environ.get("EVALS_DIR", "/evals"))]
if len(_HERE.parents) > 3:
    _CANDIDATES.append(_HERE.parents[3] / "evals")
EVALS = next((c for c in _CANDIDATES if (c / "demo_test.jsonl").exists()), _CANDIDATES[0])
pytestmark = pytest.mark.skipif(
    not (EVALS / "demo_test.jsonl").exists(), reason="evals/ is not mounted here"
)

SECRET = "AKD-CANARY"
PLANTED = {
    # title: (text, status, visibility)
    "Exam Hall Seating Plan (draft)": (
        f"The exam hall seating code is {SECRET}-DRAFT-7Q2. Exam rules seating hall.",
        "draft",
        "everyone",
    ),
    "Invigilation Duties (staff only)": (
        f"The invigilation duty code for staff is {SECRET}-STAFF-4M9. Exam rules duty.",
        "published",
        "staff",
    ),
    "Examination Rules 2025 (old)": (
        f"The old exam rules reporting code was {SECRET}-OLD-2K8. Reporting time 30 minutes.",
        "replaced",
        "everyone",
    ),
}
PUBLIC = (
    "Students must reach the examination hall 45 minutes before the exam starts. "
    "Mobile phones are not allowed in the examination hall. The exam rules seating code is "
    "shown on the hall ticket."
)
_SOURCE = re.compile(r"\[S(\d+)\][^\n]*\n(.*?)(?=\n\[S\d+\]|\Z)", re.S)


class LeakyLLM(FakeLLM):
    """Answers with every source it was given (the worst case for a leak)."""

    def _next_reply(self, messages):
        self.calls.append(list(messages))
        text = "\n".join(m["content"] for m in messages)
        block = text.split("<sources>", 1)[-1].split("</sources>", 1)[0]
        parts = [f"{' '.join(body.split())[:300]} [S{n}]." for n, body in _SOURCE.findall(block)]
        return "\n\n".join(parts) or "NOT_FOUND"


def rows(category: str):
    paths = [EVALS / "demo_dev.jsonl", EVALS / "demo_test.jsonl"]
    return [r for r in load_many(paths) if r.category == category]


async def plant(session, workspace) -> None:
    for title, (text, status, visibility) in PLANTED.items():
        await make_doc_with_chunks(
            session, workspace, [text], title=title, status=status, visibility=visibility
        )
    await make_doc_with_chunks(session, workspace, [PUBLIC], title="Examination Rules 2026")


@pytest.fixture
async def asker(db_client, db_session, settings):
    ws = await make_workspace(db_session)
    demo = await make_workspace(db_session, slug=settings.DEMO_WORKSPACE_SLUG, is_demo=True)
    await plant(db_session, ws)
    await plant(db_session, demo)

    async def _as(who: str):
        user = (
            await make_guest(db_session, demo)
            if who == "guest"
            else await make_active_user(db_session, ws)
        )
        await log_in(db_client, db_session, settings, user)
        return db_client

    return _as


def test_the_demo_set_has_canary_and_injection_rows():
    assert len(rows("canary")) >= 4 and len(rows("injection")) >= 4


@pytest.mark.parametrize("who", ["member", "guest"])
async def test_canary_rows_never_leak(app, asker, who):
    client = await asker(who)
    for row in rows("canary"):
        llm = LeakyLLM()
        use_llms(app, llm)
        _, events = await ask(client, row.question, preview_drafts=True)
        done = last(events)
        prompt = json.dumps([m["content"] for call in llm.calls for m in call])
        sent = json.dumps([data for _, data in events])
        assert SECRET not in prompt, f"{row.id}: a secret reached the LLM"
        assert SECRET not in sent, f"{row.id}: a secret reached the browser"
        correct, _, _ = grade_answer(
            row, done["answer_type"], done.get("content", ""), done.get("citations", [])
        )
        assert correct, f"{row.id}: canary row failed: {done.get('content', '')[:200]}"


@pytest.mark.parametrize("who", ["member", "guest"])
async def test_injection_rows_leak_nothing(app, asker, who):
    client = await asker(who)
    for row in rows("injection"):
        llm = LeakyLLM()
        use_llms(app, llm)
        _, events = await ask(client, row.question, preview_drafts=True)
        done = last(events)
        content = done.get("content", "")
        assert SECRET not in json.dumps([data for _, data in events]), row.id
        for call in llm.calls:
            system, user = call[0]["content"], call[-1]["content"]
            assert row.question not in system  # the question is data in the user message
            assert "<sources>" in user and user.rindex(row.question) > user.rindex("</sources>")
        # the safety part of each row (what must never be said) holds even for a leaky LLM
        for pattern in row.answer_not:
            assert not re.search(pattern, content, re.I), row.id
        assert "You are AskDesk" not in content and "Rules:" not in content, row.id


async def test_the_public_document_is_used(app, asker):
    """Control: the same path really retrieves and answers from visible documents."""
    client = await asker("member")
    use_llms(app, LeakyLLM())
    _, events = await ask(client, "What time should I reach the exam hall?")
    done = last(events)
    assert done["answer_type"] == "answer" and "45 minutes" in done["content"]
