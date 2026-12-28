"""9E E5: the public server hosts only the demo. In production the app refuses to start next to a
private workspace (unless ALLOW_PRIVATE_WORKSPACES=true), the seed creates only the demo, and
a document marked "SYNTHETIC TEST DOCUMENT" can't be published (staff are warned in dev)."""

import datetime as dt

import pytest
from sqlalchemy import func, select

from app.models import Workspace
from app.seed import SeedInput, run_seed
from app.services.demo_only import PrivateWorkspacesInProduction, ensure_demo_only
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import make_doc_with_chunks

MARKED = "SYNTHETIC TEST DOCUMENT - not a real circular. Exams start on 5 January 2027."


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session, email_domain="college.edu")


@pytest.fixture
async def staff_client(db_client, db_session, settings, ws):
    staff = await make_active_user(db_session, ws, role="staff")
    return await log_in(db_client, db_session, settings, staff)


async def _draft(db_session, ws, text):
    return await make_doc_with_chunks(
        db_session, ws, [text], title="Circular 21", status="draft", doc_date=dt.date(2026, 12, 1)
    )


# --- startup --------------------------------------------------------------------------------


async def test_production_refuses_to_start_next_to_a_private_workspace(db_session, settings, ws):
    prod = settings.model_copy(update={"ENV": "production"})
    with pytest.raises(PrivateWorkspacesInProduction, match=ws.slug):
        await ensure_demo_only(db_session, prod)


async def test_production_starts_with_only_the_demo_or_when_allowed(db_session, settings, ws):
    prod = settings.model_copy(update={"ENV": "production"})
    await ensure_demo_only(db_session, prod.model_copy(update={"ALLOW_PRIVATE_WORKSPACES": True}))
    ws.is_demo = True
    await db_session.flush()
    await ensure_demo_only(db_session, prod)  # only demo workspaces: fine


async def test_development_does_not_check(db_session, settings, ws):
    await ensure_demo_only(db_session, settings)  # ENV=test


# --- seed -----------------------------------------------------------------------------------

SEED = SeedInput(
    slug="pilot-x",
    name="Pilot",
    domain="college.edu",
    admin_email="head@college.edu",
    demo_slug="demo-x",
)


async def test_the_production_seed_creates_only_the_demo(db_session):
    report = await run_seed(db_session, SEED, lambda: "unused-password-1", demo_only=True)
    slugs = set((await db_session.scalars(select(Workspace.slug))).all())
    assert "demo-x" in slugs and "pilot-x" not in slugs
    assert any("only the demo" in line for line in report)


async def test_the_dev_seed_still_creates_both(db_session):
    await run_seed(db_session, SEED, lambda: "a-strong-admin-password", demo_only=False)
    count = await db_session.scalar(
        select(func.count()).select_from(Workspace).where(Workspace.slug.in_(["pilot-x", "demo-x"]))
    )
    assert count == 2


# --- the synthetic-document guard -----------------------------------------------------------


async def test_production_refuses_to_publish_a_synthetic_test_document(
    app, staff_client, db_session, ws
):
    app.state.settings = app.state.settings.model_copy(update={"ENV": "production"})
    doc = await _draft(db_session, ws, MARKED)
    r = await staff_client.post(f"/documents/{doc.id}/publish", headers=csrf(staff_client))
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "synthetic_test_document"


async def test_dev_publishes_it_but_the_page_warns(staff_client, db_session, ws):
    doc = await _draft(db_session, ws, MARKED)
    r = await staff_client.get(f"/documents/{doc.id}")
    assert r.json()["synthetic_test"] is True
    r = await staff_client.post(f"/documents/{doc.id}/publish", headers=csrf(staff_client))
    assert r.status_code == 200, r.text


async def test_a_normal_document_is_not_flagged(staff_client, db_session, ws):
    doc = await _draft(db_session, ws, "Exams start on 5 January 2027.")
    r = await staff_client.get(f"/documents/{doc.id}")
    assert r.json()["synthetic_test"] is False


def test_the_seed_command_has_a_demo_only_flag():
    from app.seed import parse_args

    args = parse_args(["--demo-only"])
    assert args.demo_only is True
    full = parse_args(
        ["--slug", "p", "--name", "P", "--domain", "c.edu", "--admin-email", "a@c.edu"]
    )
    assert full.demo_only is False


def test_without_demo_only_the_pilot_details_are_required(capsys):
    from app.seed import parse_args

    with pytest.raises(SystemExit):
        parse_args([])
    assert "--slug" in capsys.readouterr().err


# --- 9F Part 4: a fixed "demo today" keeps the demo right for years --------------------------


LATER = dt.date(2027, 3, 1)  # "the real date" in these tests: months after the demo's date


async def test_the_demo_answers_with_its_own_date(
    app, db_client, db_session, settings, monkeypatch
):
    from tests.ask_helpers import ask, use_llm

    monkeypatch.setattr("app.services.rag.generation.answer.today_in_kolkata", lambda: LATER)

    demo = await make_workspace(db_session, is_demo=True)
    await make_doc_with_chunks(
        db_session,
        demo,
        ["Classes are held on all working days of the semester."],
        title="Calendar",
    )
    from tests.auth_helpers import make_guest

    await log_in(db_client, db_session, settings, await make_guest(db_session, demo))
    llm = use_llm(app, "Classes are held on working days [S1].")
    await ask(db_client, "are classes held tomorrow on working days of the semester?")
    prompt = " ".join(m["content"] for m in llm.calls[-1])
    assert "2026-12-17 (Thursday)" in prompt  # DEMO_TODAY, whatever the real date is
    assert "18 December 2026" in prompt  # "tomorrow" resolved from the demo date


async def test_a_college_workspace_uses_the_real_date(
    app, db_client, db_session, settings, ws, monkeypatch
):
    from app.services.rag.generation.prompts import format_today
    from tests.ask_helpers import ask, use_llm

    monkeypatch.setattr("app.services.rag.generation.answer.today_in_kolkata", lambda: LATER)

    await make_doc_with_chunks(
        db_session, ws, ["Classes are held on all working days of the semester."], title="Calendar"
    )
    user = await make_active_user(db_session, ws)
    await log_in(db_client, db_session, settings, user)
    llm = use_llm(app, "Classes are held on working days [S1].")
    await ask(db_client, "are classes held tomorrow on working days of the semester?")
    prompt = " ".join(m["content"] for m in llm.calls[-1])
    assert format_today(LATER) in prompt


async def test_me_tells_the_web_app_the_demo_date(db_client, db_session, settings):
    from tests.auth_helpers import make_guest

    demo = await make_workspace(db_session, is_demo=True)
    await log_in(db_client, db_session, settings, await make_guest(db_session, demo))
    assert (await db_client.get("/me")).json()["workspace"]["demo_today"] == "2026-12-17"
