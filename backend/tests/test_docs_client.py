"""The dev command-line client sends cookies, the CSRF header and multipart uploads right."""

import json

import httpx
import pytest

from scripts.docs_client import ApiError, DocsClient, files_in, main, row

COOKIES = [
    ("set-cookie", "access_token=AAA; HttpOnly; Secure; Path=/; SameSite=lax"),
    ("set-cookie", "refresh_token=RRR; HttpOnly; Secure; Path=/api/auth; SameSite=lax"),
    ("set-cookie", "csrf_token=CCC; Secure; Path=/; SameSite=lax"),
]
DOC = {
    "id": "d1",
    "version": 1,
    "status": "processing",
    "doc_date": None,
    "title": "Rules",
    "failure_reason": None,
    "personal_data": None,
}


def fake_api(seen: list[httpx.Request]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/w/cse/auth/login":
            body = json.loads(request.content)
            if body["password"] != "right":
                return httpx.Response(
                    401, json={"error": {"code": "unauthorized", "message": "no"}}
                )
            return httpx.Response(200, headers=COOKIES, json={})
        if request.url.path == "/documents" and request.method == "POST":
            return httpx.Response(201, json=DOC)
        return httpx.Response(200, json=[DOC])

    return handler


def client(seen) -> DocsClient:
    return DocsClient(
        httpx.Client(base_url="http://api:8000", transport=httpx.MockTransport(fake_api(seen)))
    )


def test_login_keeps_only_session_cookies_and_sends_csrf(tmp_path):
    seen: list[httpx.Request] = []
    c = client(seen)
    c.login("cse", "staff@college.edu", "right")
    assert c.cookies == {"access_token": "AAA", "csrf_token": "CCC"}  # no refresh token

    pdf = tmp_path / "rules.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    c.upload(pdf, doc_date="2025-07-01", visibility=None)
    upload = seen[-1]
    assert upload.headers["X-CSRF-Token"] == "CCC"
    assert upload.headers["Cookie"] == "access_token=AAA; csrf_token=CCC"
    body = upload.content
    assert b'filename="rules.pdf"' in body and b"application/pdf" in body
    assert b"2025-07-01" in body and b"visibility" not in body  # empty fields are left out


def test_api_errors_are_readable():
    c = client([])
    with pytest.raises(ApiError, match="401 unauthorized"):
        c.login("cse", "x@college.edu", "wrong")


def test_personal_data_label_shows_found_then_confirmed():
    found = {**DOC, "personal_data": {"counts": {"phone": 1}}, "personal_data_confirmed_at": None}
    assert "[personal data found]" in row(found)
    confirmed = {**found, "personal_data_confirmed_at": "2026-12-16T10:00:00Z"}
    assert "[personal data confirmed]" in row(confirmed)
    assert "found]" not in row(confirmed)
    assert "personal data" not in row(DOC)


def test_folders_expand_to_pdf_and_docx_only(tmp_path):
    for name in ("a.pdf", "b.DOCX", "c.txt", "d.xlsx"):
        (tmp_path / name).write_bytes(b"x")
    assert [p.name for p in files_in([str(tmp_path)])] == ["a.pdf", "b.DOCX"]


def test_missing_email_is_a_usage_error(monkeypatch, capsys):
    monkeypatch.delenv("ASKDESK_EMAIL", raising=False)
    assert main(["list"]) == 2
    assert "--email" in capsys.readouterr().err


def test_unreachable_api_is_reported(monkeypatch, capsys):
    monkeypatch.setenv("ASKDESK_PASSWORD", "x")
    assert main(["--api", "http://127.0.0.1:9", "--email", "a@b.edu", "list"]) == 1
    assert "cannot reach the API" in capsys.readouterr().err


def test_publish_takes_several_ids_with_one_login(monkeypatch, capsys):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/w/cse/auth/login":
            return httpx.Response(200, headers=COOKIES, json={})
        if request.url.path == "/documents/bad/publish":
            return httpx.Response(
                409, json={"error": {"code": "doc_date_required", "message": "Add a date"}}
            )
        return httpx.Response(200, json={**DOC, "status": "published"})

    real_client = httpx.Client
    monkeypatch.setattr(
        "scripts.docs_client.httpx.Client",
        lambda **kw: real_client(**kw, transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setenv("ASKDESK_PASSWORD", "right")
    assert main(["--email", "a@college.edu", "publish", "d1", "bad", "d2"]) == 1
    paths = [r.url.path for r in seen]
    assert paths.count("/w/cse/auth/login") == 1
    assert paths[1:] == [
        "/documents/d1/publish",
        "/documents/bad/publish",
        "/documents/d2/publish",
        "/auth/logout",  # a run never keeps one of the 3 device places (SPEC A13)
    ]
    out = capsys.readouterr()
    assert out.out.count("published") == 2 and "REFUSED   bad: HTTP 409" in out.out
    assert "1 of 3 documents were refused" in out.err


def test_confirm_personal_data_takes_several_ids():
    from scripts.docs_client import build_parser

    args = build_parser().parse_args(["confirm-personal-data", "a", "b"])
    assert args.ids == ["a", "b"]


def test_delete_shows_the_document_then_deletes_it(monkeypatch, capsys):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/w/cse/auth/login":
            return httpx.Response(200, headers=COOKIES, json={})
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json={**DOC, "status": "published"})

    real_client = httpx.Client
    monkeypatch.setattr(
        "scripts.docs_client.httpx.Client",
        lambda **kw: real_client(**kw, transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setenv("ASKDESK_PASSWORD", "right")
    assert main(["--email", "a@college.edu", "delete", "d1"]) == 0
    assert [(r.method, r.url.path) for r in seen[1:]] == [
        ("GET", "/documents/d1"),
        ("DELETE", "/documents/d1"),
        ("POST", "/auth/logout"),
    ]
    assert seen[-2].headers["X-CSRF-Token"] == "CCC"
    assert capsys.readouterr().out.startswith("deleted   d1")


@pytest.fixture(autouse=True)
def _device_file(monkeypatch, tmp_path):
    # Never touch the real ~/.askdesk/device_id from a test.
    monkeypatch.setenv("ASKDESK_DEVICE_FILE", str(tmp_path / "askdesk-device"))


PENDING = [("set-cookie", "twofa_pending=PPP; HttpOnly; Secure; Path=/api/auth/2fa; SameSite=lax")]
DEVICE = [("set-cookie", "device_id=" + "d" * 43 + "; HttpOnly; Secure; Path=/; SameSite=lax")]


def two_factor_api(seen: list[httpx.Request], good_code: str = "123456"):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/w/cse/auth/login":
            return httpx.Response(200, headers=PENDING, json={"two_factor_required": True})
        if request.url.path == "/auth/2fa/verify":
            if "twofa_pending=PPP" not in request.headers.get("Cookie", ""):
                return httpx.Response(401, json={"error": {"code": "x", "message": "expired"}})
            if json.loads(request.content)["code"] != good_code:
                return httpx.Response(
                    401, json={"error": {"code": "invalid_code", "message": "not correct"}}
                )
            return httpx.Response(200, headers=COOKIES + DEVICE, json={})
        if request.url.path == "/auth/logout":
            return httpx.Response(204)
        return httpx.Response(200, json=[DOC])

    return handler


def two_factor_client(seen) -> DocsClient:
    transport = httpx.MockTransport(two_factor_api(seen))
    return DocsClient(httpx.Client(base_url="http://api:8000", transport=transport))


def test_login_asks_the_2fa_code_and_never_keeps_the_pending_cookie():
    seen: list[httpx.Request] = []
    c = DocsClient(
        httpx.Client(
            base_url="http://api:8000", transport=httpx.MockTransport(two_factor_api(seen))
        )
    )
    c.login("cse", "staff@college.edu", "right", ask_code=lambda: " 123456 ")
    assert [r.url.path for r in seen] == ["/w/cse/auth/login", "/auth/2fa/verify"]
    assert c.cookies == {"access_token": "AAA", "csrf_token": "CCC", "device_id": "d" * 43}
    c.list_documents()
    assert "twofa_pending" not in seen[-1].headers["Cookie"]
    assert "refresh_token" not in seen[-1].headers["Cookie"]
    c.logout()
    assert seen[-1].url.path == "/auth/logout" and "refresh_token=RRR" in seen[-1].headers["Cookie"]


def test_a_wrong_2fa_code_is_a_readable_error():
    seen: list[httpx.Request] = []
    c = DocsClient(
        httpx.Client(
            base_url="http://api:8000", transport=httpx.MockTransport(two_factor_api(seen))
        )
    )
    with pytest.raises(ApiError, match="invalid_code"):
        c.login("cse", "staff@college.edu", "right", ask_code=lambda: "000000")
    assert "twofa_pending" not in c.cookies


def test_main_asks_the_code_with_getpass_saves_the_device_and_logs_out(
    monkeypatch, capsys, tmp_path
):
    seen: list[httpx.Request] = []
    real_client = httpx.Client
    monkeypatch.setattr(
        "scripts.docs_client.httpx.Client",
        lambda **kw: real_client(**kw, transport=httpx.MockTransport(two_factor_api(seen))),
    )
    monkeypatch.setenv("ASKDESK_PASSWORD", "right")
    prompts: list[str] = []
    monkeypatch.setattr(
        "scripts.docs_client.getpass.getpass", lambda prompt: prompts.append(prompt) or "123456"
    )
    assert main(["--email", "a@college.edu", "list"]) == 0
    assert prompts == ["2FA code (6 digits, or a backup code): "]
    assert "123456" not in capsys.readouterr().out  # the code is never printed
    assert (tmp_path / "askdesk-device").read_text() == "d" * 43
    assert seen[-1].url.path == "/auth/logout"
    # The next run sends the saved device id, so the server knows this device.
    seen.clear()
    assert main(["--email", "a@college.edu", "list"]) == 0
    assert "device_id=" + "d" * 43 in seen[0].headers["Cookie"]
