"""Role matrix (SPEC A7, CLAUDE.md rule 4): every endpoint, every role, expected status.

`test_every_endpoint_is_in_the_matrix` fails as soon as a new endpoint is added without a
row here. Endpoints are read from the OpenAPI schema, so every endpoint must stay in the
schema (include_in_schema=False is not allowed in this project).

Each request is valid for the endpoint (right body, real ids, CSRF header), so the status
shows only who may call it. 401 = must log in; 403 = logged in but not allowed.
"""

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest

from app.models import (
    Escalation,
    GlossaryTerm,
    ReviewBatch,
    VerifiedAnswer,
    VerifiedAnswerSource,
)
from app.services.authentication.sessions import start_session
from tests.auth_helpers import PASSWORD, csrf, log_in, make_active_user, make_guest, totp_code
from tests.doc_helpers import fixture_bytes
from tests.factories import make_answer, make_document, make_workspace
from tests.search_helpers import add_chunk

DAY = dt.date(2025, 7, 1)

ROLES = ("anonymous", "guest", "member", "staff", "admin")


def everyone(status: int) -> dict[str, int]:
    return dict.fromkeys(ROLES, status)


LOGGED_IN = {"anonymous": 401, "guest": 200, "member": 200, "staff": 200, "admin": 200}
ADMIN_ONLY = {"anonymous": 401, "guest": 403, "member": 403, "staff": 403, "admin": 200}
# Logged in with a real account: guests (demo sessions) may only ask (SPEC A8).
ACCOUNTS = {"anonymous": 401, "guest": 403, "member": 200, "staff": 200, "admin": 200}


def staff_only(status: int) -> dict[str, int]:
    return {"anonymous": 401, "guest": 403, "member": 403, "staff": status, "admin": status}


def pdf_upload(_w: dict) -> dict:
    return {"file": ("rules.pdf", fixture_bytes("exam_rules_v1.pdf"), "application/pdf")}


@dataclass
class Row:
    expected: dict[str, int]
    body: Callable[[dict], Any] | None = None
    note: str = field(default="")
    files: Callable[[dict], dict] | None = None  # multipart upload instead of a JSON body
    params: dict | None = None  # query string
    doc: str = "doc"  # which world document fills {document_id}


# (method, path) -> who gets which status
MATRIX: dict[tuple[str, str], Row] = {
    ("GET", "/health"): Row(everyone(200)),
    # SPEC I2: browsers send CSP reports without login or CSRF header (body limit + rate limit)
    ("POST", "/csp-report"): Row(everyone(204)),
    ("GET", "/w/{slug}/public"): Row(everyone(200)),
    ("POST", "/w/{slug}/auth/signup"): Row(
        everyone(202), lambda w: {"email": "newcomer@matrix.edu"}
    ),
    ("POST", "/w/{slug}/auth/login"): Row(
        everyone(200), lambda w: {"email": w["login_user"].email, "password": PASSWORD}
    ),
    ("POST", "/auth/verify-email"): Row(
        everyone(400), lambda w: {"token": "not-a-token", "password": "matrix-pass-4471"}
    ),
    ("POST", "/auth/refresh"): Row(LOGGED_IN),
    ("POST", "/auth/logout"): Row(everyone(204)),
    ("POST", "/w/{slug}/auth/password-reset"): Row(
        everyone(202), lambda w: {"email": w["login_user"].email}
    ),
    ("POST", "/auth/password-reset/confirm"): Row(
        everyone(400), lambda w: {"token": "not-a-token", "password": "x" * 12}
    ),
    ("POST", "/auth/guest"): Row(everyone(201)),
    ("GET", "/me"): Row(LOGGED_IN),
    # 9E E1: your own branch/year/level; guests may set one for their demo session
    ("PATCH", "/me/profile"): Row(LOGGED_IN, lambda w: {}),
    # SPEC A12, A15: your own devices and password. {session_id} is another device of the
    # caller's own account, so accounts may log it out.
    ("GET", "/me/sessions"): Row(ACCOUNTS),
    ("DELETE", "/me/sessions/{session_id}"): Row(
        {**ACCOUNTS, "member": 204, "staff": 204, "admin": 204}
    ),
    ("POST", "/me/sessions/revoke-others"): Row(ACCOUNTS),
    # SPEC A10: the login's 2FA step needs the 5-minute pending cookie, which nobody here has.
    ("POST", "/auth/2fa/verify"): Row(everyone(401), lambda w: {"code": "123456"}),
    # Your own 2FA. Staff and admins already have it on (required for them): setup/enable
    # say 409, and they may not turn it off (403); the member has it off (409 where needed).
    ("GET", "/me/2fa"): Row(ACCOUNTS),
    ("POST", "/me/2fa/setup"): Row({**ACCOUNTS, "staff": 409, "admin": 409}),
    ("POST", "/me/2fa/enable"): Row(
        {**ACCOUNTS, "member": 409, "staff": 409, "admin": 409}, lambda w: {"code": "123456"}
    ),
    ("POST", "/me/2fa/disable"): Row({**ACCOUNTS, "member": 409, "staff": 403, "admin": 403}),
    ("POST", "/me/2fa/backup-codes"): Row({**ACCOUNTS, "member": 409}),
    # SPEC A14: re-auth with the password (+ the 2FA code for staff and admins)
    ("POST", "/me/reauth"): Row(
        {**ACCOUNTS, "member": 204, "staff": 204, "admin": 204},
        lambda w: {"password": PASSWORD, "code": totp_code()},
    ),
    # SPEC A10: an admin resets another user's 2FA ({user_id} = the target, who has 2FA)
    ("DELETE", "/admin/users/{user_id}/2fa"): Row(ADMIN_ONLY | {"admin": 204}),
    ("POST", "/me/password"): Row(
        {**ACCOUNTS, "member": 204, "staff": 204, "admin": 204},
        lambda w: {"current_password": PASSWORD, "new_password": "violet tram 77 ladder"},
    ),
    ("GET", "/admin/users"): Row(ADMIN_ONLY),
    # 9E E1: the college's display name and programme / year / level lists
    ("GET", "/admin/workspace"): Row(ADMIN_ONLY),
    ("PATCH", "/admin/workspace"): Row(ADMIN_ONLY, lambda w: {"name": "Matrix College"}),
    # SPEC I4: delete my data (re-auth; a login counts as one, D20). The world's admin is
    # the workspace's only admin, so deleting themselves is refused (409).
    ("DELETE", "/me"): Row({**ACCOUNTS, "member": 204, "staff": 204, "admin": 409}),
    ("DELETE", "/admin/users/{user_id}/data"): Row(ADMIN_ONLY | {"admin": 204}),
    ("PATCH", "/admin/users/{user_id}"): Row(ADMIN_ONLY, lambda w: {"role": "staff"}),
    ("GET", "/admin/audit-logs"): Row(ADMIN_ONLY),
    ("GET", "/admin/feature-flags"): Row(ADMIN_ONLY),
    ("PUT", "/admin/feature-flags/{key}"): Row(ADMIN_ONLY, lambda w: {"enabled": False}),
    # Documents (SPEC B1-B7): staff and admins only.
    ("POST", "/documents"): Row(staff_only(201), files=pdf_upload),
    ("GET", "/documents"): Row(staff_only(200)),
    ("GET", "/documents/{document_id}"): Row(staff_only(200)),
    ("GET", "/documents/{document_id}/chunks"): Row(staff_only(200)),
    ("PATCH", "/documents/{document_id}"): Row(staff_only(200), lambda w: {"visibility": "staff"}),
    ("POST", "/documents/{document_id}/versions"): Row(staff_only(201), files=pdf_upload),
    ("POST", "/documents/{document_id}/reprocess"): Row(staff_only(202), doc="failed"),
    ("POST", "/documents/{document_id}/confirm-personal-data"): Row(
        staff_only(200), doc="pii_draft"
    ),
    ("POST", "/documents/{document_id}/publish"): Row(staff_only(200), doc="draft"),
    ("POST", "/documents/{document_id}/unpublish"): Row(staff_only(200)),
    ("DELETE", "/documents/{document_id}"): Row(staff_only(204)),
    # Ask and search (SPEC D, E): everyone logged in may ask; guests may not search.
    ("POST", "/ask"): Row(LOGGED_IN, lambda w: {"question": "When is the DBMS exam?"}),
    ("GET", "/search"): Row(
        {"anonymous": 401, "guest": 403, "member": 200, "staff": 200, "admin": 200},
        params={"q": "DBMS exam"},
    ),
    # Source viewer (SPEC K1): everyone logged in. The guest lives in the demo workspace, so
    # this workspace's chunk is 404 for them, exactly like a missing id (SPEC A1).
    ("GET", "/sources/{chunk_id}"): Row(
        {"anonymous": 401, "guest": 404, "member": 200, "staff": 200, "admin": 200}
    ),
    # 9D ST6: the whole page of a citation, through the same filter
    ("GET", "/sources/{chunk_id}/page"): Row(
        {"anonymous": 401, "guest": 404, "member": 200, "staff": 200, "admin": 200}
    ),
    # 9D: the newest documents each viewer may see
    ("GET", "/whats-new"): Row(LOGGED_IN),
    # Escalations (SPEC F1): accounts ask a coordinator and read their own; staff answer.
    # {escalation_id} belongs to the member, so the member may read it too.
    ("POST", "/escalations"): Row(
        {**ACCOUNTS, "member": 201, "staff": 201, "admin": 201},
        lambda w: {"question": "Can I change my elective?"},
    ),
    ("GET", "/me/escalations"): Row(ACCOUNTS),
    ("GET", "/escalations"): Row(staff_only(200)),
    ("GET", "/escalations/{escalation_id}"): Row(ACCOUNTS),
    ("POST", "/escalations/{escalation_id}/take"): Row(staff_only(200)),
    ("POST", "/escalations/{escalation_id}/answer"): Row(
        staff_only(200), lambda w: {"answer": "Yes, until 20 July."}
    ),
    # Verified answers (SPEC F2, F4): staff and admins only. {answer_id} was proposed by a
    # third staff member, so staff and admins may approve it.
    ("GET", "/verified-answers"): Row(staff_only(200)),
    ("POST", "/verified-answers"): Row(
        staff_only(201),
        lambda w: {"question": "Q?", "answer": "A.", "document_ids": [str(w["doc"].id)]},
    ),
    ("GET", "/verified-answers/{answer_id}"): Row(staff_only(200)),
    ("POST", "/verified-answers/{answer_id}/revisions"): Row(
        staff_only(201),
        lambda w: {"question": "Q?", "answer": "A2.", "document_ids": [str(w["doc"].id)]},
    ),
    ("POST", "/verified-answers/{answer_id}/approve"): Row(staff_only(200)),
    ("POST", "/verified-answers/{answer_id}/reject"): Row(staff_only(200)),
    ("POST", "/verified-answers/{answer_id}/archive"): Row(staff_only(200)),
    # SPEC D9: reprocess a published document in place (admins only)
    ("POST", "/documents/{document_id}/reprocess-published"): Row(
        ADMIN_ONLY | {"admin": 202}, doc="doc"
    ),
    # SPEC D8: glossary (staff and admins of the workspace)
    ("GET", "/glossary"): Row(staff_only(200)),
    ("POST", "/glossary"): Row(staff_only(201), lambda w: {"term": "CGPA", "expansion": "grade"}),
    ("PATCH", "/glossary/{term_id}"): Row(staff_only(200), lambda w: {"expansion": "on duty"}),
    ("DELETE", "/glossary/{term_id}"): Row(staff_only(204)),
    # SPEC G1: feedback on your OWN answers; {message_id} is each role's own answer (the
    # guest's is in the demo workspace). Someone else's answer is 404 (test_feedback.py).
    ("PUT", "/messages/{message_id}/feedback"): Row(LOGGED_IN, lambda w: {"rating": "up"}),
    # SPEC G2, G3: staff insights and the weekly review; the key is for admins only.
    ("GET", "/insights"): Row(staff_only(200)),
    ("POST", "/reviews"): Row(staff_only(201)),
    ("GET", "/reviews"): Row(staff_only(200)),
    ("GET", "/reviews/{review_id}/answers.csv"): Row(staff_only(200)),
    ("GET", "/reviews/{review_id}/key.csv"): Row(ADMIN_ONLY),
    # D80: "why this answer?", every step of one question
    ("POST", "/debug/ask"): Row(staff_only(200), lambda w: {"question": "When is the exam?"}),
}

MATRIX |= {
    # D84: the library through the permission filter ({document_id} is not in the demo)
    ("GET", "/library"): Row(LOGGED_IN),
    ("GET", "/library/{document_id}"): Row(LOGGED_IN | {"guest": 404}),
    ("GET", "/library/{document_id}/parts/{part}"): Row(LOGGED_IN | {"guest": 404}),
    # D84: your own past chats; {conversation_id} is each role's own
    ("GET", "/conversations"): Row(LOGGED_IN),
    ("GET", "/conversations/{conversation_id}"): Row(LOGGED_IN),
    ("DELETE", "/conversations/{conversation_id}"): Row(
        {"anonymous": 401, "guest": 204, "member": 204, "staff": 204, "admin": 204}
    ),
    ("GET", "/overview"): Row(staff_only(200)),
}

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def api_endpoints(app) -> set[tuple[str, str]]:
    found = set()
    for path, operations in app.openapi()["paths"].items():
        found |= {(m.upper(), path) for m in operations if m in HTTP_METHODS}
    return found


def test_endpoint_discovery_sees_health(app):
    assert ("GET", "/health") in api_endpoints(app)


def test_every_endpoint_is_in_the_matrix(app):
    missing = api_endpoints(app) - set(MATRIX)
    assert not missing, f"add these endpoints to MATRIX: {sorted(missing)}"


def all_routes(node) -> set[tuple[str, str]]:
    """Every (method, path) the app answers, including routers wrapped by include_router
    (this FastAPI keeps them as nested router nodes)."""
    from fastapi.routing import APIRoute

    found: set[tuple[str, str]] = set()
    for route in node.routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            found |= all_routes(inner)
        elif isinstance(route, APIRoute):
            found |= {(m, route.path) for m in route.methods if m != "HEAD"}
    return found


def test_no_route_is_hidden_from_the_schema(app):
    """The matrix and the IDOR/CSRF tables (test_attacks.py) read the OpenAPI schema, so a
    route with include_in_schema=False would escape them all (found in the 9B.8 recheck)."""
    routes = all_routes(app)
    assert len(routes) >= len(MATRIX)  # the walk really sees the app's routes
    assert routes == api_endpoints(app), sorted(routes ^ api_endpoints(app))


def test_a_hidden_route_is_caught(app):
    from fastapi import APIRouter

    probe = APIRouter()

    @probe.delete("/_hidden", include_in_schema=False)
    async def _hidden() -> None:
        return None

    app.include_router(probe)
    assert all_routes(app) - api_endpoints(app) == {("DELETE", "/_hidden")}


def test_matrix_has_no_stale_rows(app):
    stale = set(MATRIX) - api_endpoints(app)
    assert not stale, f"these MATRIX rows have no endpoint: {sorted(stale)}"


def test_every_row_covers_every_role():
    for key, row in MATRIX.items():
        assert set(row.expected) == set(ROLES), f"{key} must list all roles"


def test_an_unlisted_endpoint_is_caught(app):
    from fastapi import APIRouter

    probe = APIRouter()

    @probe.post("/_probe/{item_id}")
    async def _probe(item_id: int) -> None:
        return None

    app.include_router(probe)
    assert api_endpoints(app) - set(MATRIX) == {("POST", "/_probe/{item_id}")}


@pytest.fixture
async def world(db_session, settings):
    return await build_world(db_session, settings)


async def build_world(
    db_session, settings, *, slug: str = "matrix", email_domain: str = "matrix.edu", demo=None
) -> dict:
    """One workspace with an object of every kind (also used twice by test_attacks.py:
    workspace A attacks workspace B's ids)."""
    ws = await make_workspace(db_session, slug=slug, email_domain=email_domain)
    if demo is None:
        demo = await make_workspace(db_session, slug=settings.DEMO_WORKSPACE_SLUG, is_demo=True)
    published = await make_document(db_session, ws, status="published", doc_date=DAY)
    member = await make_active_user(db_session, ws, role="member")
    escalation = Escalation(workspace_id=ws.id, user_id=member.id, question="Elective change?")
    db_session.add(escalation)
    proposer = await make_active_user(db_session, ws, role="staff")
    proposal = VerifiedAnswer(
        workspace_id=ws.id, question="Q?", answer="A.", proposed_by=proposer.id
    )
    db_session.add(proposal)
    await db_session.flush()
    db_session.add(
        VerifiedAnswerSource(
            workspace_id=ws.id, verified_answer_id=proposal.id, document_id=published.id
        )
    )
    await db_session.flush()
    w = {
        "ws": ws,
        "demo": demo,
        "member": member,
        "escalation": escalation,
        "proposal": proposal,
        "staff": await make_active_user(db_session, ws, role="staff"),
        "admin": await make_active_user(db_session, ws, role="admin"),
        "guest": await make_guest(db_session, demo),
        "login_user": await make_active_user(db_session, ws),
        # the user whose role is changed and whose 2FA an admin resets
        "target": await make_active_user(db_session, ws, two_factor=True),
        # Documents in the state each endpoint needs to succeed.
        "doc": published,
        "chunk": await add_chunk(db_session, published, "The DBMS exam is on Monday."),
        "draft": await make_document(db_session, ws, status="draft", doc_date=DAY),
        "pii_draft": await make_document(
            db_session, ws, status="draft", doc_date=DAY, pii_findings={"counts": {"phone": 1}}
        ),
        "failed": await make_document(db_session, ws, status="failed"),
        "term": await _glossary_term(db_session, ws),
    }
    for role in ("member", "staff", "admin", "guest"):  # a second device of each account
        w[f"device_{role}"] = (await start_session(db_session, settings, w[role])).session_id
    return w | await _answers_and_review(db_session, w)


async def _answers_and_review(session, w: dict) -> dict:
    """An answer of each role's own (feedback) and a review batch (SPEC G1, G3)."""
    out = {}
    for role in ("member", "staff", "admin"):
        out[f"answer_{role}"] = await make_answer(session, w["ws"], w[role])
    out["answer_guest"] = await make_answer(session, w["demo"], w["guest"])
    ws = w["ws"]
    review = ReviewBatch(
        workspace_id=ws.id,
        days=7,
        items=[{"row": "R01", "message_id": str(out["answer_member"].id)}],
    )
    session.add(review)
    await session.flush()
    out["review"] = review
    return out


async def _glossary_term(session, ws) -> GlossaryTerm:
    term = GlossaryTerm(workspace_id=ws.id, term="OD", term_key="od", expansion="on-duty")
    session.add(term)
    await session.flush()
    return term


def url_for(path: str, w: dict, role: str, row: Row) -> str:
    """The path with this world's ids. Own objects ({message_id}, {session_id}) are the
    role's own; the anonymous caller gets the member's."""
    own = role if role not in ("anonymous",) else "member"
    return path.format(
        slug=w["ws"].slug,
        user_id=w["target"].id,
        document_id=w[row.doc].id,
        chunk_id=w["chunk"].id,
        escalation_id=w["escalation"].id,
        answer_id=w["proposal"].id,
        key="verified_matching",
        term_id=w["term"].id,
        message_id=w[f"answer_{own}"].id,
        review_id=w["review"].id,
        session_id=w[f"device_{own}"],
        conversation_id=w[f"answer_{own}"].conversation_id,
        part=1,
    )


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize(("method", "path"), sorted(MATRIX))
async def test_role_gets_expected_status(
    db_client, db_session, settings, world, role, method, path
):
    if role == "anonymous":
        # Not logged in, but holding a CSRF pair: this row tests login, not CSRF.
        db_client.cookies.set("csrf_token", "anon-csrf", domain="test.local")
    else:
        await log_in(db_client, db_session, settings, world[role])
    row = MATRIX[(method, path)]
    url = url_for(path, world, role, row)
    response = await db_client.request(
        method,
        url,
        json=row.body(world) if row.body else None,
        files=row.files(world) if row.files else None,
        params=row.params,
        headers=csrf(db_client),
    )
    assert response.status_code == row.expected[role], response.text
