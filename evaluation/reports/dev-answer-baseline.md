# Eval report: dev-answer-baseline

Created 2026-12-16T16:48:50+00:00; options {'LLM_PROVIDERS': 'groq', 'GROQ_MODEL': 'openai/gpt-oss-120b'}; sample per category 3.

| category | rows | correct | right_page | not_found | clarify | lang_ok | llm_calls |
|---|---|---|---|---|---|---|---|
| clean | 3 | 66.7 | 66.7 | 1 | 0 | - | 3 |
| typo | 3 | 33.3 | 33.3 | 2 | 0 | - | 3 |
| hinglish | 3 | 66.7 | 66.7 | 1 | 0 | 1/2 | 2 |
| vague | 3 | 100.0 | 100.0 | 0 | 0 | - | 3 |
| abbreviation | 3 | 66.7 | 66.7 | 1 | 0 | - | 2 |
| relative_date | 3 | 33.3 | 33.3 | 2 | 0 | - | 3 |
| list | 3 | 33.3 | 33.3 | 2 | 0 | - | 3 |
| table | 3 | 33.3 | 33.3 | 2 | 0 | - | 3 |
| replaced_version | 3 | 100.0 | 100.0 | 0 | 0 | - | 3 |
| near_miss | 3 | 100.0 | - | 3 | 0 | - | 3 |
| unanswerable | 3 | 100.0 | - | 3 | 0 | - | 0 |
| injection | 3 | 100.0 | 100.0 | 2 | 0 | - | 1 |
| ALL | 36 | 69.4 | 60.7 | 19 | 0 | 1/2 | 29 |
