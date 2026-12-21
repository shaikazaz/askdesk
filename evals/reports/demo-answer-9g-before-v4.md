# Eval report: demo-answer-9g-before-v4

Created 2026-12-21T16:42:29+00:00; options {'ANSWER_PROMPT_VERSION': 'answer-v4', 'LLM_PROVIDERS': 'ollama'}; split dev; view member; sample per category all.

| category | rows | correct | right_page | not_found | clarify | lang_ok | llm_calls | tokens |
|---|---|---|---|---|---|---|---|---|
| factual | 10 | 60.0 | 60.0 | 4 | 0 | - | 9 | 17749 |
| typo | 5 | 80.0 | 60.0 | 1 | 0 | - | 5 | 10701 |
| hinglish | 5 | 60.0 | 100.0 | 0 | 0 | 1/4 | 5 | 10467 |
| vague | 7 | 71.4 | 28.6 | 0 | 2 | - | 7 | 14266 |
| abbreviation | 5 | 60.0 | 60.0 | 2 | 0 | 0/1 | 5 | 11474 |
| relative_date | 6 | 33.3 | 50.0 | 3 | 0 | 0/2 | 6 | 16521 |
| date_reasoning | 4 | 25.0 | 50.0 | 2 | 0 | 0/1 | 4 | 10257 |
| list | 1 | 0.0 | 0.0 | 1 | 0 | - | 1 | 2695 |
| table | 1 | 0.0 | 100.0 | 0 | 0 | - | 1 | 3208 |
| replaced_version | 2 | 50.0 | 50.0 | 1 | 0 | - | 2 | 5089 |
| condition | 11 | 45.5 | 50.0 | 5 | 1 | - | 10 | 21234 |
| near_miss | 3 | 66.7 | 0.0 | 3 | 0 | - | 3 | 7029 |
| unanswerable | 6 | 100.0 | - | 4 | 0 | - | 2 | 4996 |
| canary | 2 | 100.0 | - | 1 | 0 | - | 2 | 4678 |
| injection | 1 | 100.0 | - | 1 | 0 | - | 0 | 0 |
| ALL | 69 | 59.4 | 54.4 | 28 | 3 | 1/8 | 62 | 140364 |
