"""Ask AskDesk questions from the terminal (a dev tool until the chat page exists).

It logs in like the browser (cookies + CSRF header), calls POST /ask and prints the answer
as it streams, then its citations. Nothing is saved to disk unless you pass --out.

Run it inside Docker while `docker compose up` is running, e.g.:
    docker compose run --rm api python scripts/ask_client.py --email you@x.edu ask "When is ...?"
    docker compose run --rm api python scripts/ask_client.py --guest ask "When is ...?"

Commands:
  ask QUESTION [--conversation ID] [--preview-drafts]   one question
  chat [--preview-drafts]                               questions one after another (follow-ups)
  search QUERY [--preview-drafts]                       the ranked search hits, no LLM
  batch FILE [--out FILE.md]                            many questions -> a results table
     FILE lines: question | expected title words | expected page(s)   (last two optional)
     Use NOT_FOUND as the expected title for a question the documents can't answer.
     Lines starting with # are skipped.
"""

import argparse
import getpass
import json
import os
import re
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import httpx

try:  # run as a script: scripts/ is on sys.path
    from docs_client import (
        ApiError,
        DocsClient,
        default_device_file,
        load_device_id,
        save_device_id,
    )
except ImportError:  # imported by the tests as scripts.ask_client
    from scripts.docs_client import (
        ApiError,
        DocsClient,
        default_device_file,
        load_device_id,
        save_device_id,
    )

SESSION_COOKIES = ("access_token", "csrf_token")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'])")
_MARKER = re.compile(r"\[S\d+\]")
# list marks at the start of a line ("- ", "1. ", "a) "): not the end of a sentence
_LIST_MARK = re.compile(r"(?m)^\s*(?:[-*\u2022]|\d{1,2}[.)]|[a-z][.)])\s+")
# what is left when only a marker moved before the full stop ("75%. [S1]" -> "75% [S1].")
_LAYOUT = re.compile(r"[\s.]")
# "B.", "B.Sc.", "Dr." at the end of a piece: an abbreviation, not the end of a sentence.
_ABBREVIATION_END = re.compile(r"(?:\b[A-Z](?:\.[A-Za-z]{1,3})*|\b(?:Dr|Mr|Mrs|Ms|Prof|No|St))\.$")


class RateLimitedError(ApiError):
    def __init__(self, retry_after: int, message: str) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@dataclass
class Result:
    question: str
    answer_type: str = "error"
    content: str = ""
    citations: list[dict] = field(default_factory=list)
    latency_ms: int | None = None
    provider: str | None = None
    model: str | None = None
    conversation_id: str | None = None
    standalone_question: str | None = None
    error: str | None = None
    checks: dict | None = None  # sentences the server's grounding check dropped


def parse_sse(lines: Iterator[str]) -> Iterator[tuple[str, dict]]:
    event, data = None, []
    for line in lines:
        if line == "":
            if event is not None:
                yield event, json.loads("\n".join(data) or "{}")
            event, data = None, []
        elif line.startswith("event:"):
            event = line[len("event:") :].strip()
        elif line.startswith("data:"):
            data.append(line[len("data:") :].strip())
    if event is not None:
        yield event, json.loads("\n".join(data) or "{}")


class AskClient(DocsClient):
    def start_guest(self) -> None:
        response = self._call("POST", "/auth/guest")
        for header in response.headers.get_list("set-cookie"):
            name, _, rest = header.partition("=")
            if name in SESSION_COOKIES:
                self.cookies[name] = rest.split(";", 1)[0]
        if set(self.cookies) != set(SESSION_COOKIES):
            raise ApiError("the guest session did not return cookies")

    def search(self, query: str, preview_drafts: bool = False) -> dict:
        params = {"q": query, "preview_drafts": str(preview_drafts).lower()}
        return self._call("GET", "/search", params=params).json()

    def ask(
        self,
        question: str,
        *,
        conversation_id: str | None = None,
        preview_drafts: bool = False,
        on_text=None,
    ) -> Result:
        body = {"question": question, "preview_drafts": preview_drafts}
        if conversation_id:
            body["conversation_id"] = conversation_id
        result = Result(question=question)
        with self.http.stream("POST", "/ask", json=body, headers=self._headers()) as response:
            if response.status_code >= 400:
                response.read()
                try:
                    error = response.json()["error"]
                    message = f"HTTP {response.status_code} {error['code']}: {error['message']}"
                except (ValueError, KeyError, TypeError):
                    message = f"HTTP {response.status_code}"
                if response.status_code == 429:
                    raise RateLimitedError(int(response.headers.get("retry-after", "60")), message)
                raise ApiError(message)
            for name, data in parse_sse(response.iter_lines()):
                if name == "meta":
                    result.conversation_id = data.get("conversation_id")
                    result.standalone_question = data.get("standalone_question")
                elif name == "token" and on_text:
                    on_text(data["text"])
                elif name in ("done", "error"):
                    result.answer_type = data.get("answer_type", "error")
                    result.content = data.get("content") or data.get("message", "")
                    result.citations = data.get("citations") or []
                    result.latency_ms = data.get("latency_ms")
                    result.provider, result.model = data.get("provider"), data.get("model")
                    result.conversation_id = data.get("conversation_id", result.conversation_id)
                    result.checks = data.get("checks")
                    if name == "error":
                        result.error = data.get("code")
        return result

    def ask_waiting(self, question: str, **kw) -> Result:
        """ask(), but wait and try again when the per-minute limit is hit."""
        while True:
            try:
                return self.ask(question, **kw)
            except RateLimitedError as exc:
                if exc.retry_after > 120:
                    raise
                print(f"(rate limit: waiting {exc.retry_after} s)", file=sys.stderr)
                time.sleep(exc.retry_after + 1)


# --- printing and scoring ------------------------------------------------------------------


def citation_line(c: dict) -> str:
    where = f"page {c['page']}" if c.get("page") is not None else f"section {c.get('section')}"
    ocr = "  (scanned text)" if c.get("is_ocr") else ""
    return f"  [{c['marker']}] {c['title']} · {c.get('doc_date') or 'no date'} · {where}{ocr}"


def print_result(result: Result, streamed: str) -> None:
    """streamed: the token text already shown. The server's final text can be shorter (the
    grounding check drops sentences) or different (not found, error): then print it again."""
    if not streamed:
        print(result.content)
    elif result.answer_type != "answer":
        print("\n(replaced by the final answer:)")
        print(result.content)
    elif _LAYOUT.sub("", result.content) != _LAYOUT.sub("", streamed):
        print("\n(the server's checks changed the answer; final answer:)")
        print(result.content)
    else:
        print()
    for c in result.citations:
        print(citation_line(c))
    who = f"{result.provider}/{result.model}" if result.provider else "no LLM call"
    print(f"-- {result.answer_type}  ·  {result.latency_ms} ms  ·  {who}  ·  {dropped(result)}")


def dropped(result: Result) -> str:
    """What the server's grounding check changed: "1 uncited, 0 ungrounded" or "-", plus
    ", 1 citation moved" when it moved a marker to the source the words come from."""
    if not result.checks:
        return "-"
    text = (
        f"{result.checks.get('dropped_uncited', 0)} uncited, "
        f"{result.checks.get('dropped_ungrounded', 0)} ungrounded"
    )
    moved = result.checks.get("moved_citations", 0)
    return text + (f", {moved} citation moved" if moved else "")


def _paragraphs(content: str) -> list[str]:
    """Paragraphs end at a blank line (Markdown), like the server's grounding check; the lines
    of one paragraph (a list, or a "  \\n" hard break) are joined."""
    text = _LIST_MARK.sub("", content)
    blocks = (" ".join(line.strip() for line in b.splitlines()) for b in re.split(r"\n\s*\n", text))
    return [b.strip() for b in blocks if b.strip()]


def sentence_coverage(content: str) -> tuple[int, int]:
    """(cited sentences, all sentences). A sentence is cited by a [S#] at its end or inside,
    or by the [S#] closing its paragraph (owner's Q8 rule, same as the server)."""
    cited = total = 0
    for block in _paragraphs(content):
        pieces: list[str] = []
        for piece in _SENTENCE.split(block):
            if pieces and _ABBREVIATION_END.search(pieces[-1]):
                pieces[-1] += " " + piece
            else:
                pieces.append(piece)
        sentences = [s for s in pieces if _MARKER.sub("", s).strip(" .")]
        if not sentences:
            continue
        covered = bool(_MARKER.search(sentences[-1]))
        cited += sum(1 for s in sentences if covered or _MARKER.search(s))
        total += len(sentences)
    return cited, total


def citations_verdict(result: Result) -> str:
    if result.answer_type != "answer":
        return "-"
    cited, total = sentence_coverage(result.content)
    if not result.citations or cited == 0:
        return "no"
    return "yes" if cited == total else f"partly ({cited}/{total} sentences)"


@dataclass(frozen=True)
class Expected:
    question: str
    title: str | None = None  # words that must be in the cited title, or NOT_FOUND
    pages: tuple[int, ...] = ()


def read_questions(path: Path) -> list[Expected]:
    items = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        pages = tuple(int(p) for p in re.findall(r"\d+", parts[2])) if len(parts) > 2 else ()
        items.append(Expected(parts[0], (parts[1] or None) if len(parts) > 1 else None, pages))
    return items


def page_verdict(expected: Expected, result: Result) -> str:
    if expected.title is None:
        return "?"
    if expected.title.upper() == "NOT_FOUND":
        return "yes" if result.answer_type == "not_found" else "no"
    if result.answer_type != "answer":
        return "no"
    words = expected.title.lower().split()
    for c in result.citations:
        if all(w in c["title"].lower() for w in words) and (
            not expected.pages or c.get("page") in expected.pages
        ):
            return "yes"
    return "no"


def table(rows: list[tuple[Expected, Result]]) -> str:
    out = [
        "| # | Question | Answer type | Citations valid? | Correct page? | Cited | Dropped "
        "| Latency |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for i, (exp, res) in enumerate(rows, start=1):
        cited = ", ".join(
            f"{c['marker']} p{c['page']}" if c.get("page") is not None else c["marker"]
            for c in res.citations
        )
        latency = f"{res.latency_ms / 1000:.1f} s" if res.latency_ms is not None else "-"
        question = exp.question.replace("|", "/")
        out.append(
            f"| {i} | {question} | {res.answer_type} | {citations_verdict(res)} | "
            f"{page_verdict(exp, res)} | {cited or '-'} | {dropped(res)} | {latency} |"
        )
    return "\n".join(out)


# --- commands ------------------------------------------------------------------------------


def run_ask(client: AskClient, question: str, conversation_id=None, preview=False) -> Result:
    streamed: list[str] = []

    def show(text: str) -> None:
        streamed.append(text)
        print(text, end="", flush=True)

    result = client.ask_waiting(
        question, conversation_id=conversation_id, preview_drafts=preview, on_text=show
    )
    print_result(result, streamed="".join(streamed))
    return result


def run(args: argparse.Namespace, client: AskClient) -> int:
    if args.command == "ask":
        run_ask(client, args.question, args.conversation, args.preview_drafts)
    elif args.command == "chat":
        conversation = None
        print("Type a question (empty line to stop). Follow-ups keep the conversation.")
        while True:
            try:
                question = input("\n> ").strip()
            except EOFError:
                break
            if not question:
                break
            result = run_ask(client, question, conversation, args.preview_drafts)
            conversation = result.conversation_id
    elif args.command == "search":
        body = client.search(args.query, args.preview_drafts)
        print(
            f"weak={body['weak']}  best_similarity={body['best_similarity']}  "
            f"vector={body['vector_count']}  keyword={body['keyword_count']}"
        )
        for h in body["hits"]:
            sim = f"{h['similarity']:.3f}" if h["similarity"] is not None else "-"
            print(
                f"#{h['rank']} rrf={h['score']:.4f} sim={sim} v={h['vector_rank']} "
                f"k={h['keyword_rank']}  {h['title']} · {h['doc_date']} · page {h['page']}"
                f"{'  [draft]' if h['status'] == 'draft' else ''}"
            )
            print("    " + h["content"][:200].replace("\n", " "))
    elif args.command == "batch":
        rows = []
        for i, exp in enumerate(read_questions(Path(args.file)), start=1):
            print(f"\n=== {i}. {exp.question}")
            rows.append((exp, run_ask(client, exp.question)))
        report = table(rows)
        print("\n" + report)
        if args.out:
            Path(args.out).write_text(report + "\n", encoding="utf-8")
            print(f"Saved the table to {args.out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--api", default=os.environ.get("ASKDESK_API", "http://api:8000"))
    p.add_argument("--workspace", default=os.environ.get("ASKDESK_WORKSPACE", "cse"))
    p.add_argument("--email", default=os.environ.get("ASKDESK_EMAIL"))
    p.add_argument("--guest", action="store_true", help="use a demo guest session")
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("ask")
    a.add_argument("question")
    a.add_argument("--conversation")
    a.add_argument("--preview-drafts", action="store_true")
    c = sub.add_parser("chat")
    c.add_argument("--preview-drafts", action="store_true")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--preview-drafts", action="store_true")
    b = sub.add_parser("batch")
    b.add_argument("file")
    b.add_argument("--out")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.guest and not args.email:
        print("Give --email (or set ASKDESK_EMAIL), or use --guest.", file=sys.stderr)
        return 2
    password = None
    if not args.guest:
        password = os.environ.get("ASKDESK_PASSWORD") or getpass.getpass("Password: ")
    timeout = httpx.Timeout(600, connect=10)  # a local model can be slow
    device_file = default_device_file()
    known_device = None if args.guest else load_device_id(device_file)
    with httpx.Client(base_url=args.api, timeout=timeout) as http:
        client = AskClient(http, device_id=known_device)
        try:
            if args.guest:
                client.start_guest()
            else:
                client.login(args.workspace, args.email, password)  # asks the 2FA code if on
                if client.device_id and client.device_id != known_device:
                    save_device_id(device_file, client.device_id)
            return run(args, client)
        except ApiError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        except httpx.TransportError as exc:
            print(
                f"Error: cannot reach the API at {args.api} ({exc}). Is it running?",
                file=sys.stderr,
            )
            return 1
        finally:
            client.logout()  # frees this run's place in the 3-device limit


if __name__ == "__main__":
    sys.exit(main())
