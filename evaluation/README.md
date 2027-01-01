# Evaluation

Measures how good the search and the answers are. It is separate from the tests, which check that the code
works. Results and what they mean: [docs/EVALUATION.md](../docs/EVALUATION.md).

| Folder | What |
|---|---|
| `datasets/` | questions on the fictional demo documents, with the expected answers in the same line |
| `scripts/` | the runner, grading, the judge, comparing reports, making random PDFs |
| `reports/` | saved results of the public sets |
| `anypdf/` | generated PDFs and their reports; ignored by Git, made again from a seed |

The scripts import the backend, so they run in the api container as `python -m evaluation.scripts.<name>`.
Their tests are in `backend/tests/`.

## The question sets (SPEC H1-H3)

Two question sets, one JSON object per line, each split into a **dev** file (tuning, the judge)
and a **test** file (frozen by SHA-256 in `evaluation/datasets/frozen.json`, graded by hand through a CSV):

- `evaluation/datasets/demo_dev.jsonl`, `evaluation/datasets/demo_test.jsonl`: questions on the fictional public demo
  documents (`database/seeds/demo_docs/`). Committed. Member view.
- `private/eval/pilot_dev.jsonl`, `private/eval/pilot_test.jsonl`: questions on the pilot
  workspace, written from a student's point of view. Never committed. **Member view** (what a
  student sees); `--view staff` gives the extra staff column. The pilot documents are the real
  college documents **plus 5 synthetic upcoming documents (Circulars 14, 15, 16, Notification
  64, Academic Calendar AY 2027-28) and one new version of the 2027-28 calendar**, written for
  testing and marked "SYNTHETIC TEST DOCUMENT" in their footer. They are never presented as
  real college documents.

Older files: `evaluation/datasets/archive_dev_questions_8a.jsonl` (Prompt 8A demo set) and
`private/eval/archive/` (8A pilot set, and the first 8B draft that ran in the staff view).

Fields: `id`, `category` (factual, typo, hinglish, vague, abbreviation, relative_date,
date_reasoning, list, table, replaced_version, condition, near_miss, unanswerable, canary,
injection), `question`, `expect` (acceptable sources: `{"doc": title substring, "page": n}`),
`answer_has` (each item must appear; `a|b` = either), `answer_lacks` (must not appear),
`answer_not` (regexes that must not match, e.g. `"pg student"`), `answer_type`
(`"clarify|answer"`: both are fine; an answer must cite the row's document), `expect_not_found`,
`entries` (how many items a list must have: one more or one less is wrong, D96), `today` (fixed date), `list_docs`, `lang` (en, hinglish, te), `weak_expected` (off-topic: must
be "not found" without an LLM call), `view` (member/staff; canary rows always ask as a member),
`note`.

Run inside the api container (the runner rolls back everything it writes):

```powershell
# retrieval only, no LLM (seconds): hit@5, MRR@10, blocked questions per category
docker compose run --rm api python -m evaluation.scripts.run --set demo --label v2
docker compose run --rm api python -m evaluation.scripts.run --set pilot --view member --label v2
docker compose run --rm api python -m evaluation.scripts.run --set pilot --view staff --label v2-staff
# answers through Groq (free tier: 100 requests + 200,000 tokens per model and day)
docker compose run --rm api python -m evaluation.scripts.run --set pilot --mode answer --llm groq `
  --groq-model openai/gpt-oss-20b --sample 2 --opt ANSWER_PROMPT_VERSION=answer-v4 --label base
# the same rows again (fair before/after); test split only
docker compose run --rm api python -m evaluation.scripts.run --set pilot --mode answer --llm groq `
  --rows-from pilot-answer-base --opt ANSWER_PROMPT_VERSION=answer-v5 --label v5
docker compose run --rm api python -m evaluation.scripts.run --set demo --split test --mode answer --llm groq
# before -> after per category, and the rows that changed
docker compose run --rm api python -m evaluation.scripts.compare pilot-answer-base pilot-answer-v5 --rows
# grade an old report again with today's rules (e.g. after fixing a row)
docker compose run --rm api python -m evaluation.scripts.regrade pilot-answer-baseline --set pilot
# the judge (local llama3.2:3b, dev rows only) and its agreement with hand grades
docker compose run --rm api python -m evaluation.scripts.judge REPORT --hand hand.csv
# the hand-grade CSV of the test rows, and owner/Claude agreement after the owner's check
docker compose run --rm api python -m evaluation.scripts.handgrade make REPORT --grades grades.json
docker compose run --rm api python -m evaluation.scripts.handgrade agreement FILE.csv
# freeze the test files (once, when final); the date-check scan (no LLM)
docker compose run --rm api python -m evaluation.scripts.freeze
docker compose run --rm api python -m evaluation.scripts.datecheck_scan
```

A run stops by itself when Groq says its daily limit is reached, and says so (the report
keeps the rows answered so far). Every answer report lists LLM calls and tokens.

Grading (`evaluation/scripts/grading.py`): rules, no model: `answer_has` present, `answer_lacks` /
`answer_not` absent, the right document and page cited, "not found" for not-found rows,
clarify-or-answer rows, canary rows (nothing secret). A full date counts in any writing
(30.11.2026 = 30 November 2026). `cite_prec`: the share of cited sources that are the right page. The judge (`evaluation/scripts/judge.py`) checks
meaning claim by claim on dev rows: a rule (a number tied to a group, like "7.00 for PG
students", must be tied to it in one sentence of the cited text) and the judge model.

CI (`tests/test_offline_evals.py`) runs the demo set's canary and injection rows through
`/ask` with fakes only and a deliberately leaky fake LLM: no planted secret may appear.

Reports: `evaluation/reports/` (demo, committed) and `private/eval/reports/` (pilot, private).

## Any PDF: random documents and questions from the document itself (D81)

`anypdf` makes fictional PDFs of nine kinds (annual reports, contract + amendment, two-column
paper, handbook, manual with a chart, invoice, CV, scanned notice, lab report) with random
facts, layouts and questions. A new seed is a new set, so the code can't be tuned to a fixed
list: tune on some seeds, then measure on seeds nobody looked at.

```
docker compose exec -T api python -m evaluation.scripts.anypdf make --seed 31 --copies 2 --out /evaluation/anypdf/31
docker run --rm -v "D:/askdesk/evaluation:/work" -w /app askdesk-playwright node /work/scripts/render.mjs /work/anypdf/31
docker compose exec -T api python -m evaluation.scripts.anypdf scan --out /evaluation/anypdf/31
docker compose exec -T api python -m evaluation.scripts.run --set anypdf --folder /evaluation/anypdf/31
# with AI answers, one question of each kind (about 55,000 tokens of the daily 200,000)
docker compose exec -T api python -m evaluation.scripts.run --set anypdf --folder /evaluation/anypdf/31 --mode answer --llm groq --sample 1
```

The PDFs go into a workspace that exists only inside the run's transaction. `auto` asks your
own published documents: code makes the questions from their table rows and sentences (no AI,
no quota). Each is marked `needs_review`: it shows that a fact is findable, not that the
document was read correctly.

```
docker compose exec -T api python -m evaluation.scripts.run --set auto --workspace cse --per-doc 5
```
