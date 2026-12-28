"""Measure the verified-answer matcher (SPEC F3) on the tuning pairs with the real embedder.

Run in the api container (Ollama with bge-m3 must be up):
    python scripts/tune_verified_match.py            # table: similarity, guard, decision
    python scripts/tune_verified_match.py --write    # also save the similarities to the file

A near_miss pair must never match; a same pair should; a reworded pair may go either way.
The chosen threshold and the results are written down in docs/DECISIONS.md.
"""

import argparse
import asyncio
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.providers.ollama import OllamaEmbedder
from app.services.rag.retrieval.verified import key_terms_agree

PAIRS = Path(__file__).resolve().parents[1] / "tests" / "data" / "verified_match_pairs.json"


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="save similarities to the file")
    parser.add_argument("--threshold", type=float, default=None)
    args = parser.parse_args(argv)
    settings = get_settings()
    threshold = args.threshold or settings.VERIFIED_MATCH_MIN_SIMILARITY
    data = json.loads(PAIRS.read_text(encoding="utf-8"))
    embedder = OllamaEmbedder.from_settings(settings)
    texts = [t for p in data["pairs"] for t in (p["verified"], p["asked"])]
    vectors = await embedder.embed(texts)
    wrong = 0
    print(f"threshold {threshold:.3f}\n")
    print(f"{'kind':9} {'sim':>6} {'guard':>5} {'match':>5}  asked  |  verified")
    for i, pair in enumerate(data["pairs"]):
        sim = cosine(vectors[2 * i], vectors[2 * i + 1])
        guard = key_terms_agree(pair["asked"], pair["verified"])
        match = sim >= threshold and guard
        ok = pair["kind"] == "reworded" or match == (pair["kind"] == "same")
        wrong += not ok
        pair["bge_m3"] = round(sim, 4)
        flag = "" if ok else "  <-- WRONG"
        print(
            f"{pair['kind']:9} {sim:6.3f} {guard!s:>5} {match!s:>5}  "
            f"{pair['asked']}  |  {pair['verified']}{flag}"
        )
    near = [p["bge_m3"] for p in data["pairs"] if p["kind"] == "near_miss"]
    same = [p["bge_m3"] for p in data["pairs"] if p["kind"] == "same"]
    print(f"\nnear_miss similarity: {min(near):.3f} - {max(near):.3f}")
    print(f"same similarity:      {min(same):.3f} - {max(same):.3f}")
    print(f"wrong decisions: {wrong}")
    if args.write:
        PAIRS.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {PAIRS.name}")
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
