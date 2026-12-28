"""Freeze the test question files (SPEC H1): write their SHA-256 to evaluation/datasets/frozen.json.

    docker compose run --rm api python -m evaluation.scripts.freeze

Run it once when a test file is final. Afterwards the runner refuses a test file whose
checksum differs, and `tests/test_eval_freeze.py` fails in CI if the demo test file (in Git)
changes. The pilot test file stays in private/ (never in Git); only its checksum is kept,
which reveals nothing about the questions.
"""

import argparse
import json

from evaluation.scripts.dataset import sha256_file
from evaluation.scripts.run import DATASETS_DIR, FREEZE_FILE, PRIVATE_EVAL_DIR


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refreeze",
        action="store_true",
        help="also replace a checksum that is already frozen (on purpose only)",
    )
    args = parser.parse_args(argv)
    target = DATASETS_DIR / FREEZE_FILE
    old = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    checksums = {}
    refused = []
    for path in (DATASETS_DIR / "demo_test.jsonl", PRIVATE_EVAL_DIR / "pilot_test.jsonl"):
        if not path.exists():
            print(f"{path.name}: not here, skipped")
            continue
        digest = sha256_file(path)
        if path.name in old and old[path.name] != digest and not args.refreeze:
            # 9C2 QA3: a frozen test set must not change silently (that would hide a
            # result that got worse); --refreeze says it is meant.
            refused.append(path.name)
            print(f"{path.name}: CHANGED since it was frozen; not written (use --refreeze)")
            continue
        checksums[path.name] = digest
        print(f"{path.name}: {digest}")
    target.write_text(json.dumps(old | checksums, indent=1) + "\n", encoding="utf-8")
    print(f"written: {target}")
    return 1 if refused else 0


if __name__ == "__main__":
    raise SystemExit(main())
