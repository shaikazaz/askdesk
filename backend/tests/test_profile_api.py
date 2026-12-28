"""9E E1: the profile on /me, PATCH /me/profile, the admin's college settings and a document's
"applies to"."""

import datetime as dt
import json

import pytest

from app.models import Document, User, Workspace
from tests.auth_helpers import csrf, log_in, make_active_user, make_guest
from tests.doc_helpers import upload
from tests.factories import make_document, make_workspace

OPTIONS = {"programmes": ["CSE", "ECE", "ME"], "years": [1, 2, 3, 4], "levels": ["UG", "PG"]}


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session, email_domain="college.edu")
    workspace.settings = {"profile_options": OPTIONS}
    await db_session.flush()
    return workspace


async def _as(db_client, db_session, settings, ws, role="member"):
    user = await make_active_user(db_session, ws, role=role)
    await log_in(db_client, db_session, settings, user)
    return user


async def patch(client, path, body):
    return await client.patch(path, json=body, headers=csrf(client))


# --- the student's profile ------------------------------------------------------------------


async def test_me_has_an_empty_profile_and_the_options(db_client, db_session, settings, ws):
    await _as(db_client, db_session, settings, ws)
    me = (await db_client.get("/me")).json()
    assert me["profile"] == {"programme": None, "year": None, "level": None, "asked": False}
    assert me["workspace"]["profile_options"] == OPTIONS


async def test_two_taps_set_the_profile_and_mark_it_asked(db_client, db_session, settings, ws):
    user = await _as(db_client, db_session, settings, ws)
    r = await patch(db_client, "/me/profile", {"programme": "ECE", "year": 2})
    assert r.status_code == 200, r.text
    assert r.json()["profile"] == {"programme": "ECE", "year": 2, "level": None, "asked": True}
    await db_session.refresh(user)
    assert user.profile["programme"] == "ECE"


async def test_skip_only_marks_it_asked(db_client, db_session, settings, ws):
    await _as(db_client, db_session, settings, ws)
    r = await patch(db_client, "/me/profile", {})
    assert r.json()["profile"] == {"programme": None, "year": None, "level": None, "asked": True}


async def test_null_clears_a_field(db_client, db_session, settings, ws):
    await _as(db_client, db_session, settings, ws)
    await patch(db_client, "/me/profile", {"programme": "ECE", "year": 2, "level": "UG"})
    r = await patch(db_client, "/me/profile", {"programme": None})
    assert r.json()["profile"]["programme"] is None and r.json()["profile"]["year"] == 2


@pytest.mark.parametrize(
    "body",
    [{"programme": "Astrology"}, {"year": 7}, {"level": "PhD"}, {"year": "2"}, {"programme": ""}],
)
async def test_values_outside_the_options_are_refused(db_client, db_session, settings, ws, body):
    await _as(db_client, db_session, settings, ws)
    r = await patch(db_client, "/me/profile", body)
    assert r.status_code == 422, r.text


async def test_a_guest_can_set_a_profile_for_the_demo_session(db_client, db_session, settings):
    demo = await make_workspace(db_session, is_demo=True)
    demo.settings = {"profile_options": OPTIONS}
    await db_session.flush()
    await log_in(db_client, db_session, settings, await make_guest(db_session, demo))
    r = await patch(db_client, "/me/profile", {"programme": "ME"})
    assert r.status_code == 200, r.text
    assert r.json()["profile"]["programme"] == "ME"


# --- the admin's college settings -----------------------------------------------------------


async def test_admin_reads_and_changes_the_college_settings(db_client, db_session, settings, ws):
    await _as(db_client, db_session, settings, ws, role="admin")
    r = await db_client.get("/admin/workspace")
    assert r.json() == {"name": ws.name, **OPTIONS}
    r = await patch(
        db_client,
        "/admin/workspace",
        {"name": "Student Helpdesk (pilot)", "programmes": ["CSE", "ECE", "EEE"], "years": [1, 2]},
    )
    assert r.status_code == 200, r.text
    assert r.json() == {
        "name": "Student Helpdesk (pilot)",
        "programmes": ["CSE", "ECE", "EEE"],
        "years": [1, 2],
        "levels": ["UG", "PG"],
    }
    await db_session.refresh(ws)
    assert ws.slug != "" and ws.name == "Student Helpdesk (pilot)"  # the slug never changes


@pytest.mark.parametrize(
    "body", [{"name": ""}, {"programmes": ["<b>x</b>"]}, {"years": [0]}, {"levels": ["XX"]}]
)
async def test_bad_college_settings_are_refused(db_client, db_session, settings, ws, body):
    await _as(db_client, db_session, settings, ws, role="admin")
    r = await patch(db_client, "/admin/workspace", body)
    assert r.status_code == 422, r.text


async def test_staff_cannot_change_the_college_settings(db_client, db_session, settings, ws):
    await _as(db_client, db_session, settings, ws, role="staff")
    assert (await patch(db_client, "/admin/workspace", {"name": "x"})).status_code == 403


# --- a document's "applies to" --------------------------------------------------------------


async def test_upload_and_edit_applies_to(db_client, db_session, settings, ws, storage):
    await _as(db_client, db_session, settings, ws, role="staff")
    r = await upload(db_client, applies_to=json.dumps({"programmes": ["ECE"], "years": [2]}))
    assert r.status_code == 201, r.text
    assert r.json()["applies_to"] == {"programmes": ["ECE"], "years": [2], "levels": []}
    doc_id = r.json()["id"]
    r = await patch(
        db_client,
        f"/documents/{doc_id}",
        {"applies_to": {"programmes": [], "years": [], "levels": []}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["applies_to"] == {"programmes": [], "years": [], "levels": []}


async def test_applies_to_can_change_on_a_published_document(db_client, db_session, settings, ws):
    await _as(db_client, db_session, settings, ws, role="staff")
    doc = await make_document(db_session, ws, status="published", doc_date=dt.date(2026, 7, 1))
    r = await patch(db_client, f"/documents/{doc.id}", {"applies_to": {"programmes": ["ME"]}})
    assert r.status_code == 200, r.text
    await db_session.refresh(doc)
    assert doc.applies_to["programmes"] == ["ME"]
    assert doc.status == "published"  # ranking only: no reprocessing


async def test_applies_to_outside_the_options_is_refused(
    db_client, db_session, settings, ws, storage
):
    await _as(db_client, db_session, settings, ws, role="staff")
    r = await upload(db_client, applies_to=json.dumps({"programmes": ["Astrology"]}))
    assert r.status_code == 422, r.text
    r = await upload(db_client, applies_to="not json")
    assert r.status_code == 422, r.text


async def test_a_new_version_keeps_the_applies_to(db_client, db_session, settings, ws, storage):
    await _as(db_client, db_session, settings, ws, role="staff")
    first = (await upload(db_client, applies_to=json.dumps({"programmes": ["ECE"]}))).json()
    r = await upload(db_client, name="exam_rules_v2.pdf", path=f"/documents/{first['id']}/versions")
    assert r.status_code == 201, r.text
    assert r.json()["applies_to"]["programmes"] == ["ECE"]


def test_models_have_the_columns():
    assert "profile" in User.__table__.c and "applies_to" in Document.__table__.c
    assert "settings" in Workspace.__table__.c


# --- the terminal command (app.workspace_settings) ------------------------------------------


async def test_the_command_renames_and_sets_lists_keeping_the_slug(db_session, ws):
    from app.workspace_settings import apply

    slug = ws.slug
    report = await apply(
        db_session, slug, name="Student Helpdesk (pilot)", programmes=["CSE", "ECE"], years=4
    )
    await db_session.refresh(ws)
    assert (ws.slug, ws.name) == (slug, "Student Helpdesk (pilot)")
    assert ws.settings["profile_options"]["programmes"] == ["CSE", "ECE"]
    assert report[0] == "Name: Student Helpdesk (pilot)"


async def test_the_command_refuses_bad_input(db_session, ws):
    from app.workspace_settings import apply

    with pytest.raises(ValueError):
        await apply(db_session, "no-such-workspace", name="x")
    with pytest.raises(ValueError):
        await apply(db_session, ws.slug, programmes=["<b>bad</b>"])
