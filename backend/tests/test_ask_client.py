"""The terminal ask client: SSE parsing, guest login, 429 waits, batch table and scoring."""

import json

import httpx
import pytest

from scripts.ask_client import (
    AskClient,
    Expected,
    Result,
    citations_verdict,
    main,
    page_verdict,
    parse_sse,
    read_questions,
    run,
    sentence_coverage,
    table,
)

GUEST_COOKIES = [
    ("set-cookie", "access_token=GA; HttpOnly; Secure; Path=/; SameSite=lax"),
    ("set-cookie", "refresh_token=GR; HttpOnly; Secure; Path=/api/auth; SameSite=lax"),
    ("set-cookie", "csrf_token=GC; Secure; Path=/; SameSite=lax"),
]
CITE = {
    "marker": "S1",
    "title": "Exam rules 2025",
    "doc_date": "2025-07-16",
    "page": 2,
    "section": None,
    "is_ocr": False,
}


def sse_body(*events) -> bytes:
    return "".join(f"event: {n}\ndata: {json.dumps(d)}\n\n" for n, d in events).encode()


ANSWER_STREAM = sse_body(
    ("meta", {"conversation_id": "c1", "standalone_question": "When is the exam?"}),
    ("token", {"text": "On Monday "}),
    ("token", {"text": "[S1]."}),
    ("citation", CITE),
    (
        "done",
        {
            "answer_type": "answer",
            "content": "On Monday [S1].",
            "citations": [CITE],
            "latency_ms": 1500,
            "provider": "ollama",
            "model": "qwen2.5:3b",
            "conversation_id": "c1",
        },
    ),
)


def make_client(handler) -> AskClient:
    http = httpx.Client(base_url="http://api:8000", transport=httpx.MockTransport(handler))
    return AskClient(http)


def test_parse_sse_reads_named_events():
    lines = ANSWER_STREAM.decode().splitlines()
    events = list(parse_sse(iter(lines)))
    assert [n for n, _ in events] == ["meta", "token", "token", "citation", "done"]
    assert events[-1][1]["model"] == "qwen2.5:3b"


def test_guest_session_and_streamed_answer():
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        if request.url.path == "/auth/guest":
            return httpx.Response(201, headers=GUEST_COOKIES, json={})
        return httpx.Response(
            200, content=ANSWER_STREAM, headers={"content-type": "text/event-stream"}
        )

    client = make_client(handler)
    client.start_guest()
    assert client.cookies == {"access_token": "GA", "csrf_token": "GC"}
    shown: list[str] = []
    result = client.ask("When is the exam?", preview_drafts=True, on_text=shown.append)
    assert "".join(shown) == "On Monday [S1]."
    assert (result.answer_type, result.conversation_id, result.latency_ms) == ("answer", "c1", 1500)
    request = seen[-1]
    assert request.headers["X-CSRF-Token"] == "GC"
    assert json.loads(request.content) == {"question": "When is the exam?", "preview_drafts": True}


def test_error_event_is_reported():
    body = sse_body(
        ("meta", {}),
        (
            "error",
            {
                "answer_type": "error",
                "code": "llm_unavailable",
                "message": "The AI helper is not available",
            },
        ),
    )
    client = make_client(lambda r: httpx.Response(200, content=body))
    result = client.ask("q")
    assert (result.answer_type, result.error) == ("error", "llm_unavailable")
    assert result.content.startswith("The AI helper")


def test_rate_limit_waits_and_tries_again(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                429,
                headers={"retry-after": "3"},
                json={"error": {"code": "rate_limited", "message": "Too many"}},
            )
        return httpx.Response(200, content=ANSWER_STREAM)

    slept = []
    monkeypatch.setattr("scripts.ask_client.time.sleep", slept.append)
    result = make_client(handler).ask_waiting("q")
    assert result.answer_type == "answer" and slept == [4]


def test_daily_limit_is_not_waited_for(monkeypatch):
    def handler(request):
        return httpx.Response(
            429,
            headers={"retry-after": "40000"},
            json={"error": {"code": "rate_limited", "message": "today"}},
        )

    from scripts.ask_client import RateLimitedError

    with pytest.raises(RateLimitedError):
        make_client(handler).ask_waiting("q")


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("On Monday [S1]. In hall B [S1].", (2, 2)),
        ("On Monday [S1]. In hall B.", (1, 2)),
        ("On Monday. In hall B.", (0, 2)),
        ("- Rule one [S1]\n- Rule two [S2]", (1, 1)),
        ("On Monday. In hall B [S1].", (2, 2)),  # the closing [S1] covers the paragraph
        ("On Monday.  \nIn hall B [S1].", (2, 2)),  # a line break stays in the paragraph
        ("On Monday.\n\nIn hall B [S1].", (1, 2)),  # a blank line ends it
    ],
)
def test_sentence_coverage(content, expected):
    assert sentence_coverage(content) == expected


def test_citations_verdict():
    assert citations_verdict(Result("q", "answer", "A [S1]. B [S1].", [CITE])) == "yes"
    assert (
        citations_verdict(Result("q", "answer", "A [S1]. B.", [CITE])) == "partly (1/2 sentences)"
    )
    assert citations_verdict(Result("q", "not_found", "x")) == "-"


def test_page_verdict():
    answer = Result("q", "answer", "A [S1].", [CITE])
    assert page_verdict(Expected("q", "exam rules", (2,)), answer) == "yes"
    assert page_verdict(Expected("q", "exam rules", (3,)), answer) == "no"
    assert page_verdict(Expected("q", "hostel"), answer) == "no"
    assert page_verdict(Expected("q", "exam"), answer) == "yes"  # any page
    assert page_verdict(Expected("q"), answer) == "?"
    assert page_verdict(Expected("q", "NOT_FOUND"), Result("q", "not_found")) == "yes"
    assert page_verdict(Expected("q", "NOT_FOUND"), answer) == "no"


def test_read_questions(tmp_path):
    f = tmp_path / "q.txt"
    f.write_text(
        "# comment\n\nWhen is the exam? | exam rules | 2, 3\nWho is the dean?\n"
        "What is the canteen menu? | NOT_FOUND\n",
        encoding="utf-8",
    )
    assert read_questions(f) == [
        Expected("When is the exam?", "exam rules", (2, 3)),
        Expected("Who is the dean?"),
        Expected("What is the canteen menu?", "NOT_FOUND"),
    ]


def test_batch_prints_and_saves_a_table(tmp_path, capsys):
    questions = tmp_path / "q.txt"
    questions.write_text("When is the exam? | exam rules | 2\n", encoding="utf-8")
    out = tmp_path / "table.md"
    client = make_client(lambda r: httpx.Response(200, content=ANSWER_STREAM))
    args = type("A", (), {"command": "batch", "file": str(questions), "out": str(out)})()
    assert run(args, client) == 0
    text = out.read_text(encoding="utf-8")
    assert "| 1 | When is the exam? | answer | yes | yes | S1 p2 | - | 1.5 s |" in text
    assert "S1] Exam rules 2025 · 2025-07-16 · page 2" in capsys.readouterr().out


def test_table_handles_errors_and_pipes():
    row = table([(Expected("a | b"), Result("a | b", "error", "down"))])
    assert "| 1 | a / b | error | - | ? | - | - | - |" in row


def test_dropped_sentences_are_shown():
    from scripts.ask_client import dropped

    checks = {"dropped_uncited": 1, "dropped_ungrounded": 2}
    assert dropped(Result("q", "answer", checks=checks)) == "1 uncited, 2 ungrounded"
    assert dropped(Result("q", "answer")) == "-"
    moved = {"dropped_uncited": 0, "dropped_ungrounded": 0, "moved_citations": 1}
    assert (
        dropped(Result("q", "answer", checks=moved)) == "0 uncited, 0 ungrounded, 1 citation moved"
    )


def test_email_or_guest_is_required(monkeypatch, capsys):
    monkeypatch.delenv("ASKDESK_EMAIL", raising=False)
    assert main(["ask", "q"]) == 2
    assert "--guest" in capsys.readouterr().err


def test_unreachable_api_is_reported(capsys):
    assert main(["--api", "http://127.0.0.1:9", "--guest", "ask", "q"]) == 1
    assert "cannot reach the API" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        # Q6 and Q8 of the owner's run: "B.Sc." and "B. Tech" are not sentence ends.
        (
            "The new B.Tech in Mathematics and Computing Program starts in AY 2027-28 [S1]. "
            "The B.Sc. Mathematics Programme is discontinued from AY 2027-2028 [S2].",
            (2, 2),
        ),
        (
            "The B. Tech 7th Semester Regular examinations were not postponed in December 2026. "
            "They will proceed as originally scheduled (07th December 2026 onwards). [S1]",
            (2, 2),
        ),
        ("Contact Dr. Rao in room 4 [S1]. Fees are due [S2].", (2, 2)),
        # answer-v2 run, Q7: "a." is a list mark, not the end of a sentence
        ("Used for:\na. Field data collection\nLaboratory chemicals\nSensors etc [S1].", (1, 1)),
        ("Steps:\n1. Apply online.\n2. Pay the fee [S1].", (2, 2)),
    ],
)
def test_abbreviations_do_not_end_sentences(content, expected):
    assert sentence_coverage(content) == expected


def test_a_shortened_final_answer_is_printed(capsys):
    """Answer-v2 run, Q8: the server dropped an uncited sentence, but the terminal still showed
    only the streamed text. The final text must be printed when it differs."""
    from scripts.ask_client import print_result

    streamed = "Not postponed in December. They proceed as planned [S1]."
    result = Result("q", "answer", "They proceed as planned [S1].")
    print_result(result, streamed=streamed)
    out = capsys.readouterr().out
    assert "(the server's checks changed the answer; final answer:)" in out
    assert "-- answer" in out  # footer still printed
    assert "They proceed as planned [S1]." in out


def test_an_unchanged_answer_is_not_printed_twice(capsys):
    from scripts.ask_client import print_result

    print_result(Result("q", "answer", "On Monday [S1]."), streamed="On Monday [S1].")
    out = capsys.readouterr().out
    assert "On Monday" not in out and "final answer" not in out


def test_a_moved_marker_is_not_reported_as_a_change(capsys):
    """The server writes "75% [S1]." for the streamed "75%. [S1]": nothing was removed."""
    from scripts.ask_client import print_result

    print_result(Result("q", "answer", "It is 75% [S1]."), streamed="It is 75%. [S1]")
    assert "final answer" not in capsys.readouterr().out


def test_a_moved_citation_is_printed(capsys):
    """Q2 after the wording check: streamed "[S1]", final "[S2]"."""
    from scripts.ask_client import print_result

    print_result(Result("q", "answer", "One week [S2]."), streamed="One week. [S1]")
    out = capsys.readouterr().out
    assert "final answer" in out and "One week [S2]." in out
