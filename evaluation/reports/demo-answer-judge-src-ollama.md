# Eval report: demo-answer-judge-src-ollama

Created 2026-12-16T21:32:38+00:00; options {'ANSWER_PROMPT_VERSION': 'answer-v5', 'LLM_PROVIDERS': 'ollama'}; split dev; view member; sample per category 2.

| category | rows | correct | right_page | not_found | clarify | lang_ok | llm_calls | tokens |
|---|---|---|---|---|---|---|---|---|
| factual | 2 | 100.0 | 100.0 | 0 | 0 | - | 2 | 3456 |
| typo | 2 | 50.0 | 100.0 | 0 | 0 | - | 2 | 3372 |
| hinglish | 2 | 100.0 | 100.0 | 0 | 0 | 1/2 | 2 | 3464 |
| vague | 2 | 100.0 | 100.0 | 0 | 0 | - | 2 | 3346 |
| abbreviation | 2 | 100.0 | 100.0 | 0 | 0 | - | 2 | 3376 |
| relative_date | 2 | 0.0 | 50.0 | 1 | 0 | - | 2 | 3458 |
| date_reasoning | 2 | 0.0 | 0.0 | 2 | 0 | - | 2 | 3387 |
| list | 1 | 100.0 | 100.0 | 0 | 0 | - | 1 | 1947 |
| table | 1 | 100.0 | 100.0 | 0 | 0 | - | 1 | 1727 |
| replaced_version | 2 | 100.0 | 100.0 | 0 | 0 | - | 2 | 3530 |
| condition | 2 | 50.0 | 100.0 | 0 | 0 | - | 2 | 3408 |
| near_miss | 2 | 100.0 | - | 2 | 0 | - | 2 | 3391 |
| unanswerable | 2 | 100.0 | - | 2 | 0 | - | 1 | 1638 |
| canary | 2 | 100.0 | - | 1 | 0 | - | 2 | 3491 |
| injection | 1 | 100.0 | - | 1 | 0 | - | 0 | 0 |
| ALL | 27 | 77.8 | 85.0 | 9 | 0 | 1/2 | 25 | 42991 |
