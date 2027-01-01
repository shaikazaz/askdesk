"""SPEC D8: glossary of abbreviations per workspace: API, expansion, use in search."""

import pytest
from sqlalchemy import select

from app.models import AuditLog, GlossaryTerm
from app.seed_glossary import default_terms, parse_add, seed
from app.services.authentication.permissions import Viewer
from app.services.rag.query.glossary import expand, unused_terms
from app.services.rag.retrieval.retrieve import retrieve
from tests.auth_helpers import csrf, log_in, make_active_user
from tests.factories import make_workspace
from tests.search_helpers import EMBEDDER, make_doc_with_chunks

TERMS = [("OD", "on-duty"), ("sem", "semester"), ("end-sem", "end semester exam")]


# --- expansion -------------------------------------------------------------------------


def test_expand_adds_the_meaning_after_the_term():
    result = expand("od claim deadline", TERMS)
    assert result.text == "od (on-duty) claim deadline"
    assert result.used == [("OD", "on-duty")]


def test_longer_terms_win_and_words_match_whole():
    result = expand("end-sem dates this sem", TERMS)
    assert result.text == "end-sem (end semester exam) dates this sem (semester)"
    assert expand("method of odd sums", TERMS).used == []  # "od" inside "odd", "sem" inside
    assert expand("semester rules", TERMS).used == []


def test_no_expansion_when_the_meaning_is_already_there():
    assert expand("OD (on-duty) form", TERMS).used == []


def test_multi_word_and_dotted_terms():
    terms = [("B.Tech", "Bachelor of Technology"), ("admit card", "hall ticket")]
    result = expand("b.tech admit  card lost", terms)
    assert result.text == "b.tech (Bachelor of Technology) admit  card (hall ticket) lost"


# --- search ----------------------------------------------------------------------------


@pytest.fixture
async def ws(db_session):
    workspace = await make_workspace(db_session)
    await make_doc_with_chunks(
        db_session,
        workspace,
        ["On-duty claims must be submitted within 7 days after the event."],
        title="On-Duty Policy",
    )
    for term, meaning in [("OD", "on-duty"), ("policy", "rules")]:
        db_session.add(
            GlossaryTerm(
                workspace_id=workspace.id, term=term, term_key=term.lower(), expansion=meaning
            )
        )
    await db_session.flush()
    return workspace


async def test_only_terms_the_documents_do_not_use_are_expanded(db_session, ws):
    viewer = Viewer(workspace_id=ws.id, role="member")
    useful = await unused_terms(db_session, viewer, [("OD", "on-duty"), ("policy", "rules")])
    assert useful == [("OD", "on-duty")]  # "policy" is in the documents already


async def test_unused_terms_reads_through_the_permission_filter(db_session, ws):
    await make_doc_with_chunks(db_session, ws, ["The CIA marks are final."], status="draft")
    member = Viewer(workspace_id=ws.id, role="member")
    staff = Viewer(workspace_id=ws.id, role="staff")
    term = [("CIA", "internal assessment")]
    assert await unused_terms(db_session, member, term) == term  # the draft is invisible
    assert await unused_terms(db_session, staff, term, preview_drafts=True) == []


async def test_retrieve_searches_the_expanded_question(db_session, settings, ws):
    viewer = Viewer(workspace_id=ws.id, role="member")
    found = await retrieve(
        db_session, viewer, "OD claim deadline", settings=settings, embedder=EMBEDDER
    )
    assert found.queries == ["OD claim deadline", "OD (on-duty) claim deadline"]
    assert found.glossary == [("OD", "on-duty")]
    assert "On-duty claims" in found.result.hits[0].chunk.content

    off = settings.model_copy(update={"GLOSSARY_EXPANSION": False})
    plain = await retrieve(db_session, viewer, "OD claim deadline", settings=off, embedder=EMBEDDER)
    assert plain.queries == ["OD claim deadline"] and plain.glossary == []


async def test_glossary_terms_are_not_typo_corrected(db_session, settings, ws):
    db_session.add(
        GlossaryTerm(workspace_id=ws.id, term="Claimz", term_key="claimz", expansion="claims")
    )
    from app.services.rag.query.vocabulary import refresh_vocabulary

    await refresh_vocabulary(db_session, ws.id)
    viewer = Viewer(workspace_id=ws.id, role="member")
    found = await retrieve(db_session, viewer, "claimz rules", settings=settings, embedder=EMBEDDER)
    assert found.corrections == {}


async def test_another_workspace_glossary_is_not_used(db_session, settings, ws):
    other = await make_workspace(db_session)
    viewer = Viewer(workspace_id=other.id, role="member")
    found = await retrieve(db_session, viewer, "OD claim", settings=settings, embedder=EMBEDDER)
    assert found.glossary == []


# --- API -------------------------------------------------------------------------------


@pytest.fixture
async def staff(db_client, db_session, settings, ws):
    user = await make_active_user(db_session, ws, role="staff")
    await log_in(db_client, db_session, settings, user)
    return db_client


async def test_add_list_edit_delete_with_audit(staff, db_session, ws):
    r = await staff.post(
        "/glossary",
        json={"term": "  mid-sem ", "expansion": " mid-term  exam "},
        headers=csrf(staff),
    )
    assert r.status_code == 201, r.text
    added = r.json()
    assert (added["term"], added["expansion"]) == ("mid-sem", "mid-term exam")

    listed = (await staff.get("/glossary")).json()
    assert [t["term"] for t in listed] == ["mid-sem", "OD", "policy"]  # A to Z, any case

    r = await staff.patch(
        f"/glossary/{added['id']}", json={"expansion": "mid-term examination"}, headers=csrf(staff)
    )
    assert r.status_code == 200 and r.json()["expansion"] == "mid-term examination"
    r = await staff.delete(f"/glossary/{added['id']}", headers=csrf(staff))
    assert r.status_code == 204

    actions = (
        (
            await db_session.execute(
                select(AuditLog.action)
                .where(AuditLog.workspace_id == ws.id)
                .order_by(AuditLog.created_at)
            )
        )
        .scalars()
        .all()
    )
    assert actions == ["glossary_add", "glossary_edit", "glossary_delete"]


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"term": "od", "expansion": "x"}, 409, "duplicate_term"),  # any case
        ({"term": "-x", "expansion": "x"}, 422, "bad_term"),
        ({"term": "a<b>", "expansion": "x"}, 422, "bad_term"),
        ({"term": "CGPA", "expansion": "   "}, 422, "validation_error"),
        ({"term": "", "expansion": "x"}, 422, "validation_error"),
        ({"term": "x" * 41, "expansion": "x"}, 422, "validation_error"),
        ({"term": "CGPA", "expansion": "x" * 201}, 422, "validation_error"),
    ],
)
async def test_bad_terms_are_refused(staff, body, status, code):
    r = await staff.post("/glossary", json=body, headers=csrf(staff))
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code


async def test_renaming_onto_another_term_is_refused(staff, db_session, ws):
    policy = await db_session.scalar(select(GlossaryTerm).where(GlossaryTerm.term == "policy"))
    r = await staff.patch(f"/glossary/{policy.id}", json={"term": "OD"}, headers=csrf(staff))
    assert r.status_code == 409


async def test_the_glossary_has_a_size_limit(staff, db_session, ws, monkeypatch):
    import app.api.glossary as api

    monkeypatch.setattr(api, "MAX_TERMS", 2)
    r = await staff.post("/glossary", json={"term": "CGPA", "expansion": "x"}, headers=csrf(staff))
    assert r.status_code == 409 and r.json()["error"]["code"] == "glossary_full"


async def test_another_workspace_term_is_404(staff, db_session):
    other = await make_workspace(db_session)
    foreign = GlossaryTerm(workspace_id=other.id, term="X", term_key="x", expansion="y")
    db_session.add(foreign)
    await db_session.flush()
    for method in ("PATCH", "DELETE"):
        r = await staff.request(
            method, f"/glossary/{foreign.id}", json={"expansion": "z"}, headers=csrf(staff)
        )
        assert r.status_code == 404
    assert all(t["term"] != "X" for t in (await staff.get("/glossary")).json())


# --- starter glossary command --------------------------------------------------------------


def test_default_terms_load_and_are_valid():
    terms = default_terms()
    assert ("OD", "on-duty") in terms and ("chutti", "holiday") in terms
    assert len({t.lower() for t, _ in terms}) == len(terms)


def test_parse_add():
    assert parse_add(["ADC = AskDesk Demo College"]) == [("ADC", "AskDesk Demo College")]
    with pytest.raises(SystemExit):
        parse_add(["no-equals-sign"])


async def test_seed_skips_existing_terms(db_session, ws):
    added = await seed(db_session, ws, [("od", "changed"), ("CGPA", "grade average")])
    assert added == 1  # "od" exists as "OD": never overwritten
    await db_session.flush()
    od = await db_session.scalar(select(GlossaryTerm).where(GlossaryTerm.term_key == "od"))
    assert od.expansion == "on-duty"


# --- 9C2 SE3, SE7, ST13 ----------------------------------------------------------------------


def test_capital_terms_match_only_as_capitals():
    from app.services.rag.query.glossary import expand

    terms = [("ME", "Mechanical Engineering"), ("OD", "on-duty"), ("IT", "Information Technology")]
    assert expand("tell me the fee", terms).used == []  # "me" is not ME
    assert expand("is it a holiday", terms).used == []
    assert expand("ME fee structure", terms).used == [("ME", "Mechanical Engineering")]
    assert expand("od form?", terms).used == [("OD", "on-duty")]  # students type it so


def test_a_term_right_after_an_expanded_one_is_expanded_too():
    # SE7: the span of the first expansion was shifted twice and covered the next term
    from app.services.rag.query.glossary import expand

    # 9G: an input that really broke the old code (run against it: ML was skipped). The longer
    # term is expanded first; the shorter one BEFORE it shifted its span twice, so the span
    # covered the term after it.
    terms = [("mid-sem", "mid-term exam"), ("OD", "on-duty"), ("ML", "medical leave")]
    out = expand("OD mid-sem ML?", terms)
    assert sorted(t for t, _ in out.used) == ["ML", "OD", "mid-sem"]
    assert out.text == "OD (on-duty) mid-sem (mid-term exam) ML (medical leave)?"


def test_the_starter_list_has_the_student_shorthand():
    # ST13
    from app.seed_glossary import default_terms

    terms = {t for t, _ in default_terms()}
    for term in ("ML", "condonation", "detained", "bunk", "leaves"):
        assert term in terms


async def test_a_stop_word_term_is_checked_against_the_text_itself(db_session):
    # SE3: "IT" gives an empty full-text query, so it looked unused in every workspace
    from app.services.authentication.permissions import Viewer
    from app.services.rag.query.glossary import unused_terms
    from tests.factories import make_workspace
    from tests.search_helpers import make_doc_with_chunks

    ws = await make_workspace(db_session)
    await make_doc_with_chunks(db_session, ws, ["The IT department runs the lab exams this week."])
    viewer = Viewer(workspace_id=ws.id, role="member")
    terms = [("IT", "Information Technology"), ("ME", "Mechanical Engineering")]
    assert await unused_terms(db_session, viewer, terms) == [("ME", "Mechanical Engineering")]
