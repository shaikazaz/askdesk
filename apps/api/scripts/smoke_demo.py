"""Smoke check of a fresh install (9F Part 4): a demo guest asks the first "Try these"
question through the real API and must get its verified answer.

    docker compose exec -T api python scripts/smoke_demo.py [--base http://localhost:8000]

Exit code 0 = the demo answers; 1 = it doesn't (the reason is printed). Used by the weekly
"fresh clone" CI job, which follows the README's commands.
"""

import argparse
import json
import sys

import httpx

QUESTION = "When should I reach the exam hall?"
EXPECT = "45 minutes"


def parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in fields:
            events.append((fields["event"], json.loads(fields.get("data", "{}"))))
    return events


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8000")
    base = parser.parse_args(argv).base
    with httpx.Client(base_url=base, timeout=60) as client:
        guest = client.post("/auth/guest")
        if guest.status_code != 201:
            print(f"guest session: HTTP {guest.status_code} {guest.text[:200]}")
            return 1
        # The cookies are Secure (production setting); over plain http to localhost they are
        # sent by hand, like the browser does for localhost.
        cookies = dict(guest.cookies)
        headers = {"X-CSRF-Token": cookies.get("csrf_token", "")}
        answer = client.post("/ask", json={"question": QUESTION}, cookies=cookies, headers=headers)
        if answer.status_code != 200:
            print(f"ask: HTTP {answer.status_code} {answer.text[:200]}")
            return 1
        done = next((data for name, data in parse_sse(answer.text) if name == "done"), None)
        if (
            not done
            or done.get("answer_type") != "verified"
            or EXPECT not in done.get("content", "")
        ):
            print(f"unexpected answer: {json.dumps(done)[:300]}")
            return 1
    print(f"ok: the demo answered {QUESTION!r} from its verified answer")
    return 0


if __name__ == "__main__":
    sys.exit(main())
