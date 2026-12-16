"""Freeze the test question files (SPEC H1): write their SHA-256 to evals/frozen.json.

    docker compose run --rm api python -m app.evals.freeze

Run it once when a test file is final. Afterwards the runner refuses a test file whose
checksum differs, and `tests/test_eval_freeze.py` fails in CI if the demo test file (in Git)
changes. The pilot test file stays in private/ (never in Git); only its checksum is kept,
which reveals nothing about the questions.
"""

import json

from app.evals.dataset import sha256_file
from app.evals.run import EVALS_DIR, FREEZE_FILE, PRIVATE_EVAL_DIR


def main() -> int:
    checksums = {}
    for path in (EVALS_DIR / "demo_test.jsonl", PRIVATE_EVAL_DIR / "pilot_test.jsonl"):
        if path.exists():
            checksums[path.name] = sha256_file(path)
            print(f"{path.name}: {checksums[path.name]}")
        else:
            print(f"{path.name}: not here, skipped")
    target = EVALS_DIR / FREEZE_FILE
    old = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    target.write_text(json.dumps(old | checksums, indent=1) + "\n", encoding="utf-8")
    print(f"written: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
