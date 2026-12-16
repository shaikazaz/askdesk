# Evals (SPEC H1, H2)

Two question sets, one JSON object per line:

- `dev_questions.jsonl`: questions on the fictional public demo documents (`demo_docs/`). Committed.
- `private/eval/pilot_questions.jsonl`: questions on the real pilot documents. Never committed.

Fields: `id`, `category` (clean, typo, hinglish, vague, abbreviation, relative_date, list, table,
replaced_version, near_miss, unanswerable, injection), `question`, `expect` (acceptable sources:
`{"doc": title substring, "page": n}`), `answer_has` (each item must appear; `a|b` = either),
`answer_lacks`, `expect_not_found`, `today` (relative_date rows), `list_docs` (list rows),
`lang` (en, hinglish, te), `weak_expected` (off-topic: must be "not found" without an LLM call), `note`.

Run inside the api container (the runner rolls back everything it writes):

```powershell
# retrieval only, no LLM (seconds): hit@5, MRR@10, blocked questions per category
docker compose run --rm api python -m app.evals.run --set dev --label baseline
docker compose run --rm api python -m app.evals.run --set pilot --label baseline
# one setting changed for one run
docker compose run --rm api python -m app.evals.run --set pilot --label no-or --opt SEARCH_OR_FALLBACK=false
# answers through Groq (free tier: 100 requests/day per model): 3 rows per category
docker compose run --rm api python -m app.evals.run --set pilot --mode answer --llm groq --sample 3 --label baseline
# before -> after per category, and the rows that changed
docker compose run --rm api python -m app.evals.compare pilot-retrieval-baseline pilot-retrieval-d5 --rows
```

Reports: `evals/reports/` (dev, committed) and `private/eval/reports/` (pilot, private).
Answers are graded by rules, not by a judge model: `answer_has` items present, the right
document and page cited, "not found" for not-found rows.
