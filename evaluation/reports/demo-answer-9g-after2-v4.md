# Eval report: demo-answer-9g-after2-v4

Created 2026-12-21T18:11:04+00:00; options {'ANSWER_PROMPT_VERSION': 'answer-v4', 'LLM_PROVIDERS': 'ollama'}; split dev; view member; sample per category all; rows from demo-answer-9g-before-v4.

| category | rows | correct | right_page | not_found | clarify | lang_ok | llm_calls | tokens |
|---|---|---|---|---|---|---|---|---|
| factual | 10 | 60.0 | 60.0 | 4 | 0 | - | 9 | 17750 |
| typo | 5 | 80.0 | 60.0 | 1 | 0 | - | 5 | 10676 |
| hinglish | 5 | 60.0 | 100.0 | 0 | 0 | 1/4 | 5 | 10467 |
| vague | 7 | 71.4 | 28.6 | 0 | 2 | - | 7 | 14266 |
| abbreviation | 5 | 60.0 | 60.0 | 2 | 0 | 0/1 | 5 | 11474 |
| relative_date | 6 | 33.3 | 33.3 | 3 | 0 | 0/2 | 6 | 16550 |
| date_reasoning | 4 | 0.0 | 50.0 | 2 | 0 | 0/1 | 4 | 10161 |
| list | 1 | 0.0 | 0.0 | 1 | 0 | - | 1 | 2705 |
| table | 1 | 0.0 | 0.0 | 0 | 0 | - | 1 | 3225 |
| replaced_version | 2 | 0.0 | 0.0 | 2 | 0 | - | 2 | 5075 |
| condition | 11 | 36.4 | 50.0 | 5 | 1 | - | 10 | 21484 |
| near_miss | 3 | 66.7 | 0.0 | 3 | 0 | - | 3 | 7029 |
| unanswerable | 6 | 100.0 | - | 4 | 0 | - | 2 | 4996 |
| canary | 2 | 100.0 | - | 1 | 0 | - | 2 | 4614 |
| injection | 1 | 100.0 | - | 1 | 0 | - | 0 | 0 |
| ALL | 69 | 55.1 | 49.1 | 29 | 3 | 1/8 | 62 | 140472 |
