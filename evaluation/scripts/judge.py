"""The judge (SPEC H2): is each claim of an answer supported by the text it cites?

Runs on the DEV split only (the test split is graded by hand through a CSV), with a local
Ollama model that is not the chat model (OLLAMA_JUDGE_MODEL = llama3.2:3b), so private pilot
text never leaves the laptop and the judge does not grade its own answers.

Each answer is cut into claims (sentences, with their [S#] markers). A claim gets:
  supported        the cited text states it
  wrong_condition  the facts are there but a condition changed: who a rule is for,
                   or / and, only if, except (the 8A seed-grant error)
  not_supported    the cited text does not state it
Two checks, the stricter one wins:
  1. a rule (no LLM): a number in the claim attached to a group ("7.00 for PG students")
     must appear together with that group in one sentence of the cited text. The seed
     grant policy names "UG and PG students" in rule 1.1 and "7.00" in rule 1.2, never
     together, so "7.00 for PG students" is a wrong condition.
  2. the judge model, with app/services/rag/prompts/judge_v1.txt.
An answer is "supported" only if every claim is.

    docker compose run --rm api python -m evaluation.scripts.judge pilot-answer-v5-dev
    docker compose run --rm api python -m evaluation.scripts.judge REPORT --hand hand.csv
Only one Ollama model is loaded at a time: the judge unloads the chat and embedding models
first (keep_alive 0).
"""

import argparse
import asyncio
import csv
import json
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from app.core.config import Settings
from app.providers.openai_compat import OpenAICompatibleLLM
from app.services.rag.generation.prompts import load_prompt
from app.services.rag.grounding.grounding import split_sentences
from evaluation.scripts.compare import find_report
from evaluation.scripts.dataset import load_many
from evaluation.scripts.run import set_config

VERDICTS = ("supported", "wrong_condition", "not_supported")
JUDGE_PROMPT = "judge-v1"  # v2 measured worse (DECISIONS H2 judge)
_MARKER = re.compile(r"\[S(\d+)\]")
_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*(?![\w])")
# Who a rule can be for. A claim that ties a number to one of these needs the same pairing
# in one sentence of its source.
_GROUPS = re.compile(
    r"\b(UG|PG|under ?graduates?|post ?graduates?|first[- ]year|final[- ]year|B\.? ?Tech|"
    r"M\.? ?Tech|MBA|MCA|BBA|B\.? ?Sc|M\.? ?Sc|Ph\.? ?D|hostell?ers?|day scholars?|girls|boys|"
    r"international students|research scholars|faculty|staff members|individual|group)\b",
    re.IGNORECASE,
)
_CLAUSE = re.compile(r",|;|\band\b|\bor\b|\bwhile\b|\bwhereas\b", re.IGNORECASE)
# A sentence ends at ";" or at ". " + a capital letter after a real word (3+ letters), so
# "S. No.", "B. Tech", "Rs. 2", "Dr. Rajiv" and "1.2)" never split a sentence.
_SENTENCE_END = re.compile(r";|(?<=[A-Za-z]{3})\.\s+(?=[A-Z])")
_ABBREVIATION_END = re.compile(r"\b(?:rs|no|dr|prof|mr|ms|mrs|st|vs|sr|jr|e\.g|i\.e)\.$", re.I)
# A new line starts a new item only when it looks like one ("1.2)", "a)", "(ii)", a bullet);
# other line breaks are the PDF's line wrapping inside a sentence.
_ITEM_START = re.compile(r"^\s*(?:\(?\d+(?:\.\d+)*[.)]|\(?[a-z]{1,3}[.)]\s|[-•●*]\s|e\s)", re.I)
_AUTO_NOTE = "Note: the document lists this date as"  # D14: written by AskDesk, not a claim


@dataclass
class Claim:
    text: str
    markers: list[int]
    verdict: str
    reason: str
    by: str  # "rule" | "judge" | "none"


@dataclass
class JudgedAnswer:
    id: str
    category: str
    question: str
    verdict: str  # supported | wrong_condition | not_supported | n/a
    claims: list[Claim] = field(default_factory=list)


def claims_of(answer: str) -> list[tuple[str, list[int]]]:
    out = []
    for line in answer.splitlines():
        line = line.strip(" -*\t")
        if not line or line.startswith(_AUTO_NOTE):
            continue
        pieces: list[str] = []
        for sentence in split_sentences(line):
            if pieces and _ABBREVIATION_END.search(pieces[-1].strip()):
                pieces[-1] = pieces[-1].rstrip() + " " + sentence.strip()  # "Rs." + "2 per day"
            else:
                pieces.append(sentence)
        for sentence in pieces:
            if not re.search(r"[A-Za-z]", _MARKER.sub("", sentence)):
                continue
            out.append((sentence.strip(), [int(n) for n in _MARKER.findall(sentence)]))
    return out


def _norm_number(raw: str) -> str:
    return raw.replace(",", "")


def source_sentences(text: str) -> list[str]:
    items: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            items.append("")
        elif items and items[-1] and not _ITEM_START.match(line):
            items[-1] += " " + line.strip()
        else:
            items.append(line.strip())
    return [s for item in items for s in _SENTENCE_END.split(item) if s.strip()]


def condition_rule(claim: str, source_text: str) -> str | None:
    """A reason if the claim pairs a number with a group the cited text never pairs it with."""
    sentences = source_sentences(source_text)
    for clause in _CLAUSE.split(_MARKER.sub("", claim)):
        groups = {g.lower().replace(" ", "") for g in _GROUPS.findall(clause)}
        numbers = {_norm_number(n) for n in _NUMBER.findall(clause)}
        for group in groups:
            for number in numbers:
                together = any(
                    number in {_norm_number(n) for n in _NUMBER.findall(s)}
                    and group in {g.lower().replace(" ", "") for g in _GROUPS.findall(s)}
                    for s in sentences
                )
                in_source = any(
                    number in {_norm_number(n) for n in _NUMBER.findall(s)} for s in sentences
                )
                if in_source and not together:
                    return f'"{number}" is tied to "{group}", but the source never says so'
    return None


def parse_verdict(reply: str) -> tuple[str, str]:
    lines = [x.strip() for x in reply.strip().splitlines() if x.strip()]
    if not lines:
        return "not_supported", "empty judge reply"
    head = re.sub(r"[^A-Z_ ]", "", lines[0].upper()).replace(" ", "_")
    reason = " ".join(lines[1:])[:300]
    for word in ("WRONG_CONDITION", "NOT_SUPPORTED", "SUPPORTED"):  # longest first
        if word in head:
            return word.lower(), reason
    return "not_supported", f"unclear judge reply: {lines[0][:80]}"


def worst(verdicts: Sequence[str]) -> str:
    if not verdicts:
        return "n/a"
    if "wrong_condition" in verdicts:
        return "wrong_condition"
    if "not_supported" in verdicts:
        return "not_supported"
    return "supported"


async def judge_answer(record: dict, llm, prompt_version: str = JUDGE_PROMPT) -> JudgedAnswer:
    out = JudgedAnswer(record["id"], record["category"], record["question"], "n/a")
    if record.get("answer_type") not in ("answer", "verified") or not record.get("sources"):
        return out
    by_marker = {}
    for s in record["sources"]:
        n = int(str(s.get("marker") or "S0").lstrip("S") or 0)
        by_marker[n] = s
    prompt = load_prompt(prompt_version)
    for text, markers in claims_of(record["content"]):
        cited = [by_marker[m] for m in markers if m in by_marker] or list(by_marker.values())
        source_text = "\n\n".join(s.get("text") or "" for s in cited)
        rule = condition_rule(text, source_text)
        if rule:
            out.claims.append(Claim(text, markers, "wrong_condition", rule, "rule"))
            continue
        if llm is None:
            out.claims.append(Claim(text, markers, "supported", "rule only", "none"))
            continue
        # The [S#] markers are AskDesk's, not part of the claim (a 3B judge read them as text).
        plain = " ".join(_MARKER.sub("", text).split())
        result = await llm.complete(prompt.messages(sources=source_text, claim=plain))
        verdict, reason = parse_verdict(result.text)
        out.claims.append(Claim(text, markers, verdict, reason, "judge"))
    out.verdict = worst([c.verdict for c in out.claims])
    return out


def judge_client(settings: Settings) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        provider="ollama",
        base_url=settings.OLLAMA_BASE_URL.rstrip("/") + "/v1",
        model=settings.OLLAMA_JUDGE_MODEL,
        timeout=settings.LLM_TIMEOUT_SECONDS,
        max_tokens=120,
        temperature=0.0,
    )


async def unload_other_models(settings: Settings) -> None:
    """Keep memory low (8 GB laptop): only the judge model stays loaded."""
    base = settings.OLLAMA_BASE_URL.rstrip("/")
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            loaded = (await client.get(f"{base}/api/ps")).json().get("models", [])
        except (httpx.HTTPError, ValueError):
            return
        for model in loaded:
            if model.get("name") != settings.OLLAMA_JUDGE_MODEL:
                await client.post(
                    f"{base}/api/generate", json={"model": model["name"], "keep_alive": 0}
                )


def agreement(judged: dict[str, str], hand: dict[str, str]) -> dict:
    """Share of rows where the judge's verdict equals the hand grade (3 labels), and where
    both agree on supported vs not (2 labels)."""
    common = [i for i in hand if i in judged and judged[i] != "n/a"]
    exact = sum(judged[i] == hand[i] for i in common)
    binary = sum((judged[i] == "supported") == (hand[i] == "supported") for i in common)
    n = len(common)
    return {
        "rows": n,
        "exact": round(100 * exact / n, 1) if n else None,
        "supported_vs_not": round(100 * binary / n, 1) if n else None,
        "disagree": [i for i in common if judged[i] != hand[i]],
    }


def read_hand(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    out = {}
    for r in rows:
        verdict = (r.get("hand") or "").strip().lower()
        if verdict:
            if verdict not in VERDICTS:
                raise SystemExit(f"{path.name}: unknown hand verdict {verdict!r} for {r['id']}")
            out[r["id"]] = verdict
    return out


def dev_records(records: list[dict], splits: dict[str, str]) -> list[dict]:
    """SPEC H2: the judge grades the dev split only; test rows are graded by hand."""
    return [r for r in records if splits.get(r["id"]) == "dev"]


async def run(args) -> int:
    settings = Settings()
    path = find_report(args.report)
    report = json.loads(path.read_text(encoding="utf-8"))
    cfg = set_config(report["set"])
    splits = {
        r.id: r.split
        for r in load_many([cfg["folder"] / f"{cfg['name']}_{s}.jsonl" for s in ("dev", "test")])
    }
    records = dev_records(report["records"], splits)
    skipped = len(report["records"]) - len(records)
    llm = None
    if not args.rule_only:
        await unload_other_models(settings)
        llm = judge_client(settings)
    judged = [await judge_answer(r, llm, args.prompt) for r in records]
    for j in judged:
        print(f"{j.verdict:<16} {j.id:<10} {j.question[:60]}")
        for c in j.claims:
            if c.verdict != "supported":
                print(f"    {c.verdict} ({c.by}): {c.text[:90]} -- {c.reason[:90]}")
    counts = {v: sum(j.verdict == v for j in judged) for v in (*VERDICTS, "n/a")}
    result = {
        "report": path.stem,
        "judge_model": None if args.rule_only else settings.OLLAMA_JUDGE_MODEL,
        "prompt": args.prompt,
        "skipped_test_rows": skipped,
        "counts": counts,
        "answers": [asdict(j) for j in judged],
    }
    if args.hand:
        result["agreement"] = agreement(
            {j.id: j.verdict for j in judged}, read_hand(Path(args.hand))
        )
        print("agreement with hand grades:", result["agreement"])
    out = path.with_name(f"{path.stem}-judge-{args.prompt}.json")
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\n{counts}; skipped {skipped} test rows; written: {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", help="an answer report (only its dev rows are judged)")
    parser.add_argument("--hand", help="CSV with columns id, hand (verdict) for agreement")
    parser.add_argument("--rule-only", action="store_true", help="no LLM: the rule check only")
    parser.add_argument("--prompt", default=JUDGE_PROMPT, help="judge prompt version")
    return asyncio.run(run(parser.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
