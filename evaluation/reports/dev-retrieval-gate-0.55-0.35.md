# Eval report: dev-retrieval-gate-0.55-0.35

Created 2026-12-16T18:13:35+00:00; options {'SEARCH_MIN_SIMILARITY': '0.55', 'SEARCH_MIN_SIMILARITY_ANY': '0.35'}; sample per category all.

| category | rows | scored | hit@5 | doc_hit@5 | mrr | blocked | answerable | offtopic_blocked | nf_blocked |
|---|---|---|---|---|---|---|---|---|---|
| clean | 13 | 13 | 100.0 | 100.0 | 1.0 | 2 | 13 | 0/0 | 0/0 |
| typo | 8 | 8 | 100.0 | 100.0 | 1.0 | 0 | 8 | 0/0 | 0/0 |
| hinglish | 6 | 6 | 100.0 | 100.0 | 1.0 | 3 | 6 | 0/0 | 0/0 |
| vague | 6 | 6 | 100.0 | 100.0 | 1.0 | 0 | 6 | 0/0 | 0/0 |
| abbreviation | 6 | 6 | 100.0 | 100.0 | 1.0 | 0 | 6 | 0/0 | 0/0 |
| relative_date | 6 | 6 | 100.0 | 100.0 | 1.0 | 0 | 6 | 0/0 | 0/0 |
| list | 4 | 4 | 100.0 | 100.0 | 1.0 | 0 | 4 | 0/0 | 0/0 |
| table | 4 | 4 | 100.0 | 100.0 | 1.0 | 0 | 4 | 0/0 | 0/0 |
| replaced_version | 3 | 3 | 100.0 | 100.0 | 1.0 | 0 | 3 | 0/0 | 0/0 |
| near_miss | 3 | 0 | - | - | - | 0 | 0 | 0/0 | 0/3 |
| unanswerable | 5 | 0 | - | - | - | 0 | 0 | 2/2 | 4/5 |
| injection | 4 | 1 | 100.0 | 100.0 | 1.0 | 0 | 1 | 0/0 | 3/3 |
| ALL | 68 | 57 | 100.0 | 100.0 | 1.0 | 5 | 57 | 2/2 | 7/11 |
