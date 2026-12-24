"""A scripted AI for the engine of services/ai_rag. It answers each step from what the prompt of
that step holds, as a real model does: it can only point at sources it was given."""

import json
import re
from collections.abc import Callable

from app.providers.fakes import FakeLLM

SOURCE = re.compile(r"^\[S(\d+)\] .*$", re.M)


def step_of(messages) -> str:
    system = messages[0]["content"]
    for step, words in (
        ("plan", "You plan how"),
        ("evidence", "You read document sources"),
        ("compose", "You write the answer"),
        ("verify", "You are a strict checker"),
    ):
        if system.startswith(words):
            return step
    return "other"


def sources_in(prompt: str) -> dict[int, str]:
    block = prompt.split("<sources>")[-1].split("</sources>")[0]
    marks = list(SOURCE.finditer(block))
    ends = [m.start() for m in marks[1:]] + [len(block)]
    return {int(m[1]): block[m.end() : e] for m, e in zip(marks, ends, strict=True)}


def fact(name, quote, statement, part=1):
    return {"id": name, "quote": quote, "statement": statement, "subquestion": part}


class ScriptedAI(FakeLLM):
    """plan: the planner's reply. facts: found in whatever round their quote is in the sources.
    blocks: the writer's. verdict: claim text -> True/False. Any of them may be a function."""

    def __init__(
        self,
        plan: dict,
        facts=(),
        blocks=(),
        *,
        calculations=(),
        conflicts=(),
        follow_up=(),
        verdict: Callable[[str], bool | None] = lambda claim: True,
        always_missing=(),
        **kw,
    ) -> None:
        super().__init__(provider=kw.pop("provider", "ollama"), **kw)
        self.plan, self.facts, self.blocks = plan, list(facts), blocks
        self.calculations, self.conflicts = list(calculations), list(conflicts)
        self.follow_up, self.verdict = list(follow_up), verdict
        self.always_missing = list(always_missing)
        self.steps: list[str] = []
        self.prompts: dict[str, list[str]] = {}
        self.found: set[str] = set()

    def _next_reply(self, messages) -> str:
        self.calls.append(list(messages))
        step, prompt = step_of(messages), messages[1]["content"]
        self.steps.append(step)
        self.prompts.setdefault(step, []).append(prompt)
        return json.dumps(getattr(self, f"_{step}")(prompt))

    def _other(self, prompt):
        return "NOT_FOUND"

    def _plan(self, prompt):
        return self.plan

    def _evidence(self, prompt):
        sources = sources_in(prompt)
        facts = []
        for f in self.facts:
            at = next((n for n, text in sources.items() if f["quote"] in text), None)
            if f.get("anywhere"):  # a made-up quote points at any source
                at = min(sources)
            if at is not None and f["id"] not in self.found:
                facts.append({k: v for k, v in f.items() if k != "anywhere"} | {"source": at})
        self.found |= {f["id"] for f in facts}
        left = [f for f in self.facts if f["id"] not in self.found]
        missing = [{"subquestion": f["subquestion"], "what": f["statement"]} for f in left]
        missing += [{"subquestion": 1, "what": w} for w in self.always_missing]
        return {
            "facts": facts,
            "calculations": [] if left else self.calculations,
            "conflicts": [] if left else self.conflicts,
            "missing": missing,
            "follow_up_queries": self.follow_up if missing else [],
            "complete": not missing,
        }

    def _compose(self, prompt):
        return {"blocks": list(self.blocks)}

    def _verify(self, prompt):
        claims = re.findall(r"^Claim (\d+): (.*)$", prompt, re.M)
        said = [(int(n), self.verdict(text)) for n, text in claims]
        return {
            "verdicts": [
                {"claim": n, "verdict": "supported" if ok else "unsupported", "reason": "x"}
                for n, ok in said
                if ok is not None
            ]
        }


def plan(*queries, entities=(), **more):
    subs = [{"question": q, "attributes": [], "queries": [q]} for q in queries]
    return {"intent": "find facts", "entities": list(entities), "subquestions": subs} | more


def bullet(text, *evidence, kind="bullet"):
    return {"kind": kind, "text": text, "evidence": list(evidence)}
