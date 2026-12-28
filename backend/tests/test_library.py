"""D84: the library, document details (category, department, "changes a part of") and the
staff overview. A member never sees more here than search shows them."""

import uuid

import pytest

from app.models import Escalation, Feedback
from app.services.documents.categories import CATEGORIES, guess_category
from app.services.documents.library import joined_text
from tests.auth_helpers import csrf, log_in, make_active_user, make_guest
from tests.factories import make_answer, make_document, make_workspace
from tests.search_helpers import DAY, add_chunk, make_doc_with_chunks


@pytest.fixture
async def ws(db_session):
    return await make_workspace(db_session)


@pytest.fixture
def sign_in(db_client, db_session, settings, ws):
    async def as_role(role="member"):
        user = await make_active_user(db_session, ws, role=role)
        await log_in(db_client, db_session, settings, user)
        return user

    return as_role


def cite(doc) -> list[dict]:
    return [{"n": 1, "marker": "S1", "document_id": str(doc.id), "title": doc.title, "page": 1}]


@pytest.mark.parametrize(
    ("title", "category"),
    [
        ("Academic_Calendar_AY_2026-27", "calendar"),
        ("Circular 14 - Revised Schedule of Odd Semester Exams", "exams"),
        ("Holiday list 2026", "holidays"),
        ("Student Attendance Policy", "attendance"),
        ("Message about pride", "other"),  # "ride", "bus" only as whole words
        ("Business plan", "other"),
    ],
)
def test_the_title_gives_the_category(title, category):
    assert guess_category(title) == category
    assert category in CATEGORIES


async def test_a_document_made_without_the_upload_page_gets_a_category(db_session, ws):
    """The demo's seed builds documents itself: its library must not be all "Other"."""
    doc = await make_document(db_session, ws, title="Holiday list 2027", doc_date=DAY)
    assert doc.category == "holidays"


async def titles(client, **params):
    response = await client.get("/library", params=params)
    assert response.status_code == 200, response.text
    return [i["title"] for i in response.json()["items"]]


async def test_members_browse_only_what_they_may_read(db_client, db_session, ws, sign_in):
    other = await make_workspace(db_session)
    await make_document(db_session, ws, title="Open", status="published", doc_date=DAY)
    hidden = [
        await make_document(
            db_session, ws, title="Staff", status="published", doc_date=DAY, visibility="staff"
        ),
        await make_document(db_session, other, title="Theirs", status="published", doc_date=DAY),
    ]
    for status in ("draft", "failed", "replaced", "unpublished", "processing"):
        hidden.append(
            await make_document(db_session, ws, title=status, status=status, doc_date=DAY)
        )
    await sign_in()
    body = (await db_client.get("/library")).json()
    assert body["total"] == 1 and [i["title"] for i in body["items"]] == ["Open"]
    for doc in hidden:
        assert (await db_client.get(f"/library/{doc.id}")).status_code == 404
        assert (await db_client.get(f"/library/{doc.id}/parts/1")).status_code == 404
    await sign_in("staff")
    assert await titles(db_client) == ["Open", "Staff"]


async def test_search_and_filters(db_client, db_session, ws, sign_in):
    for title, category, department in (
        ("Exam fee 100% waiver", "fees", "Finance Office"),
        ("Exam schedule", "exams", "Examination Cell"),
        ("Sports day", "events", None),
    ):
        await make_document(
            db_session, ws, title=title, category=category, department=department,
            status="published", doc_date=DAY,
        )  # fmt: skip
    await sign_in()
    assert await titles(db_client, q="exam") == ["Exam fee 100% waiver", "Exam schedule"]
    assert await titles(db_client, q="cell exam") == ["Exam schedule"]
    assert await titles(db_client, q="100%") == ["Exam fee 100% waiver"]
    assert await titles(db_client, q="_") == []  # not a wildcard
    assert await titles(db_client, category="events") == ["Sports day"]
    assert await titles(db_client, department="Finance Office") == ["Exam fee 100% waiver"]
    assert await titles(db_client, limit=1, offset=1) == ["Exam schedule"]
    body = (await db_client.get("/library")).json()
    assert body["departments"] == ["Examination Cell", "Finance Office"]
    assert {c["value"]: c["count"] for c in body["categories"]} == {
        "exams": 1, "fees": 1, "events": 1,
    }  # fmt: skip


async def test_popular_is_what_answers_used_most(db_client, db_session, ws, sign_in):
    docs = [
        await make_document(db_session, ws, title=t, status="published", doc_date=DAY)
        for t in ("Never used", "Used once", "Used twice")
    ]
    user = await sign_in()
    await make_answer(db_session, ws, user, citations=cite(docs[1]))
    await make_answer(db_session, ws, user, citations=cite(docs[2]) * 2)
    await make_answer(db_session, ws, user, citations=cite(docs[2]))
    await make_answer(db_session, ws, user, citations=cite(docs[0]), origin="preview")
    assert await titles(db_client, sort="popular") == ["Used twice", "Used once"]


async def test_reading_a_document_page_by_page(db_client, db_session, ws, sign_in):
    doc = await make_doc_with_chunks(db_session, ws, [], title="Rules")
    doc.page_count = 9
    row = "Day: Monday, Exam: DBMS"
    await add_chunk(db_session, doc, f"Table of exams.\n{row}\nBring your identity card.", page=2)
    await add_chunk(db_session, doc, row, page=2)  # the row is stored once more on its own
    await add_chunk(db_session, doc, "Bring your identity card.\nNo phones.", page=2)
    await add_chunk(db_session, doc, "Last page.", page=9, is_ocr=True)
    await sign_in()
    body = (await db_client.get(f"/library/{doc.id}")).json()
    assert body["parts"] == [2, 9] and body["has_pages"]
    page = (await db_client.get(f"/library/{doc.id}/parts/2")).json()
    assert page["content"] == (f"Table of exams.\n{row}\nBring your identity card.\nNo phones.")
    assert (await db_client.get(f"/library/{doc.id}/parts/9")).json()["is_ocr"] is True
    assert (await db_client.get(f"/library/{doc.id}/parts/3")).status_code == 404


async def test_a_word_file_is_read_in_parts(db_client, db_session, ws, sign_in):
    doc = await make_doc_with_chunks(db_session, ws, [], title="Handbook")
    for i in range(10):
        await add_chunk(db_session, doc, f"Paragraph number {i}.", page=None)
    await sign_in()
    body = (await db_client.get(f"/library/{doc.id}")).json()
    assert body["parts"] == [1, 2] and not body["has_pages"]
    second = (await db_client.get(f"/library/{doc.id}/parts/2")).json()["content"]
    assert second == "Paragraph number 8.\n\nParagraph number 9."


def test_joining_keeps_every_text_once():
    class Piece:
        def __init__(self, content):
            self.content = content

    pieces = [Piece("One two three four five."), Piece("two three four five. Six."), Piece(" ")]
    assert joined_text(pieces) == "One two three four five. Six."
    assert joined_text([]) == ""


# --- document details ---------------------------------------------------------------------------


async def test_staff_set_category_department_and_relation(db_client, db_session, ws, sign_in):
    base = await make_document(db_session, ws, title="Calendar", status="published", doc_date=DAY)
    change = await make_document(db_session, ws, title="Notice", status="published", doc_date=DAY)
    staff = await sign_in("staff")

    async def patch(doc, **body):
        return await db_client.patch(f"/documents/{doc.id}", json=body, headers=csrf(db_client))

    response = await patch(
        change, category="exams", department="  Exam   Cell ", amends_id=str(base.id)
    )
    assert response.status_code == 200, response.text
    body = (await db_client.get(f"/documents/{change.id}")).json()
    assert (body["category"], body["department"]) == ("exams", "Exam Cell")
    assert body["amends_title"] == "Calendar" and body["status"] == "published"
    assert (await patch(change, category="secrets")).status_code == 422
    assert (await patch(change, amends_id=str(change.id))).status_code == 409
    assert (await patch(base, amends_id=str(change.id))).status_code == 409
    assert (await patch(change, amends_id=str(uuid.uuid4()))).status_code == 404
    listed = (await db_client.get("/documents", params={"q": "notice", "category": "exams"})).json()
    assert [d["id"] for d in listed] == [str(change.id)]
    assert (await db_client.get("/documents", params={"department": "Nobody"})).json() == []
    assert staff.email  # the names of uploaders are for staff: see the next test

    await sign_in()
    shown = (await db_client.get(f"/library/{base.id}")).json()
    assert shown["changed_by"]["title"] == "Notice" and "uploaded_by" not in shown
    assert (await db_client.get(f"/library/{change.id}")).json()["changes"]["title"] == "Calendar"


async def test_a_relation_never_names_a_document_the_reader_may_not_see(
    db_client, db_session, ws, sign_in
):
    base = await make_document(db_session, ws, title="Calendar", status="published", doc_date=DAY)
    await make_document(
        db_session, ws, title="Secret plan", status="draft", doc_date=DAY, amends_id=base.id
    )
    await sign_in()
    assert (await db_client.get(f"/library/{base.id}")).json()["changed_by"] is None


async def test_staff_see_who_uploaded_and_published(db_client, db_session, ws, sign_in):
    staff = await sign_in("staff")
    doc = await make_document(
        db_session,
        ws,
        status="published",
        doc_date=DAY,
        uploaded_by=staff.id,
        published_by=staff.id,
    )
    (row,) = (await db_client.get("/documents")).json()
    assert row["uploaded_by"] == row["published_by"] == staff.email
    assert (await db_client.get(f"/documents/{doc.id}")).json()["uploaded_by"] == staff.email


# --- the overview and the new insights ------------------------------------------------------------


async def test_the_overview_counts_only_this_college(db_client, db_session, ws, sign_in):
    other = await make_workspace(db_session)
    for where in (ws, other):
        await make_document(db_session, where, status="published", doc_date=DAY)
        await make_document(db_session, where, status="draft", pii_findings={"counts": {"p": 1}})
        await make_document(db_session, where, status="draft")
        await make_document(db_session, where, status="failed")
        asker = await make_active_user(db_session, where)
        for status in ("open", "in_progress", "answered"):
            kw = {"answer": "Yes."} if status == "answered" else {}
            db_session.add(
                Escalation(
                    workspace_id=where.id, user_id=asker.id, question="Q?", status=status, **kw
                )
            )
    await db_session.flush()
    await sign_in("staff")
    body = (await db_client.get("/overview")).json()
    assert body["documents"] == 4 and body["by_status"]["draft"] == 2
    assert body["by_status"]["failed"] == 1 and body["personal_data_to_check"] == 1
    assert (body["open_escalations"], body["unassigned_escalations"]) == (2, 1)
    assert body["answers_to_approve"] == body["answers_to_review"] == 0


async def test_insights_show_common_questions_used_documents_and_why_not_found(
    db_client, db_session, ws, sign_in
):
    doc = await make_document(db_session, ws, title="Rules", status="published", doc_date=DAY)
    user = await sign_in("staff")
    for question in ("When do the exams start?", "when do exams start", "Where is the gym?"):
        await make_answer(db_session, ws, user, question=question, citations=cite(doc))
    await make_answer(db_session, ws, user, question="Hostel tax?", answer_type="not_found")
    await make_answer(
        db_session, ws, user, question="Bus 9876543210?", answer_type="not_found", model="m"
    )
    body = (await db_client.get("/insights")).json()
    assert [q["count"] for q in body["common_questions"]] == [2]
    assert body["used_documents"] == [{"document_id": str(doc.id), "title": "Rules", "count": 3}]
    assert (body["not_found_no_match"], body["not_found_no_answer"]) == (1, 1)


# --- past chats -----------------------------------------------------------------------------------


async def test_your_own_chats_latest_first(db_client, db_session, ws, sign_in):
    stranger = await make_active_user(db_session, ws)
    await make_answer(db_session, ws, stranger, question="Someone else asked this")
    user = await sign_in()
    first = await make_answer(db_session, ws, user, question="Fees 50% off?")
    await make_answer(db_session, ws, user, question="Exams?")
    listed = (await db_client.get("/conversations")).json()
    assert {c["title"] for c in listed} == {"Fees 50% off?", "Exams?"}
    assert all(c["questions"] == 1 for c in listed)
    found = (await db_client.get("/conversations", params={"q": "50%"})).json()
    assert [c["id"] for c in found] == [str(first.conversation_id)]
    body = (await db_client.get(f"/conversations/{first.conversation_id}")).json()
    assert [m["role"] for m in body["messages"]] == ["user", "assistant"]
    assert body["messages"][1]["content"].startswith("The DBMS exam")


@pytest.mark.parametrize("change", [{"status": "unpublished"}, {"status": "replaced"},
                                    {"visibility": "staff"}])  # fmt: skip
async def test_an_old_answer_is_held_back_when_its_source_is(
    db_client, db_session, ws, sign_in, change
):
    doc = await make_doc_with_chunks(db_session, ws, ["Text."], title="Rules")
    user = await sign_in()
    answer = await make_answer(
        db_session, ws, user, content="The code is mango [S1].", citations=cite(doc)
    )
    url = f"/conversations/{answer.conversation_id}"
    assert "mango" in (await db_client.get(url)).text
    for key, value in change.items():
        setattr(doc, key, value)
    await db_session.flush()
    response = await db_client.get(url)
    last = response.json()["messages"][1]
    assert last["withheld"] is True and last["citations"] == []
    assert "mango" not in response.text and "Rules" not in response.text


async def test_a_piece_with_a_new_id_is_marked_as_moved(db_client, db_session, ws, sign_in):
    doc = await make_doc_with_chunks(db_session, ws, ["Text."], title="Rules")
    user = await sign_in()
    citation = cite(doc)[0] | {"chunk_id": str(uuid.uuid4())}
    answer = await make_answer(db_session, ws, user, citations=[citation])
    body = (await db_client.get(f"/conversations/{answer.conversation_id}")).json()
    assert body["messages"][1]["withheld"] is False
    assert body["messages"][1]["citations"][0]["moved"] is True


async def test_deleting_a_chat_keeps_the_question_to_a_coordinator(
    db_client, db_session, ws, sign_in
):
    user = await sign_in()
    answer = await make_answer(db_session, ws, user)
    question = Escalation(workspace_id=ws.id, user_id=user.id, message_id=answer.id, question="Q?")
    db_session.add_all(
        [question, Feedback(workspace_id=ws.id, user_id=user.id, message_id=answer.id, rating="up")]
    )
    await db_session.flush()
    url = f"/conversations/{answer.conversation_id}"
    assert (await db_client.delete(url)).status_code == 403  # no CSRF header
    assert (await db_client.delete(url, headers=csrf(db_client))).status_code == 204
    assert (await db_client.get(url)).status_code == 404
    await db_session.refresh(question)
    assert question.message_id is None and question.question == "Q?"


async def test_a_guest_has_a_history_too(db_client, db_session, settings):
    demo = await make_workspace(db_session, slug=settings.DEMO_WORKSPACE_SLUG, is_demo=True)
    guest = await make_guest(db_session, demo)
    await make_answer(db_session, demo, guest, question="Demo question?")
    await log_in(db_client, db_session, settings, guest)
    assert len((await db_client.get("/conversations")).json()) == 1
