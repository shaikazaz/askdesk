"""Helpers for /ask tests: a scripted LLM chain and a Server-Sent Events parser."""

import json

from httpx import AsyncClient, Response

from app.providers.chain import LLMChain
from app.providers.fakes import FakeLLM
from tests.auth_helpers import csrf


def use_llms(app, *clients: FakeLLM, retries: int = 0) -> None:
    app.state.llm_chain = LLMChain(clients, retries=retries, backoff_seconds=0)


def use_llm(app, *replies: str, **kw) -> FakeLLM:
    """Answer with these replies (one per LLM call) from a fake "ollama" provider."""
    kw.setdefault("provider", "ollama")
    kw.setdefault("model", "qwen-fake")
    llm = FakeLLM(list(replies), **kw)
    use_llms(app, llm)
    return llm


def parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((fields["event"], json.loads(fields["data"])))
    return events


async def ask(client: AsyncClient, question: str, **body) -> tuple[Response, list]:
    response = await client.post("/ask", json={"question": question, **body}, headers=csrf(client))
    events = parse_sse(response.text) if response.status_code == 200 else []
    return response, events


def names(events) -> list[str]:
    return [name for name, _ in events]


def shown_text(events) -> str:
    return "".join(data["text"] for name, data in events if name == "token")


def last(events) -> dict:
    return events[-1][1]


def all_prompt_text(llm: FakeLLM) -> str:
    return "\n".join(m["content"] for call in llm.calls for m in call)
