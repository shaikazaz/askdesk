# Eval report: dev-retrieval-d5w0.5

Created 2026-12-16T16:33:35+00:00; options {'SEARCH_OR_WEIGHT': '0.5'}; sample per category all.

| category | rows | scored | hit@5 | doc_hit@5 | mrr | blocked | answerable | offtopic_blocked | nf_blocked |
|---|---|---|---|---|---|---|---|---|---|
| clean | 13 | 13 | 100.0 | 100.0 | 1.0 | 3 | 13 | 0/0 | 0/0 |
| typo | 8 | 8 | 100.0 | 100.0 | 1.0 | 0 | 8 | 0/0 | 0/0 |
| hinglish | 6 | 6 | 100.0 | 100.0 | 1.0 | 2 | 6 | 0/0 | 0/0 |
| vague | 6 | 6 | 100.0 | 100.0 | 0.889 | 0 | 6 | 0/0 | 0/0 |
| abbreviation | 6 | 6 | 100.0 | 100.0 | 1.0 | 2 | 6 | 0/0 | 0/0 |
| relative_date | 6 | 6 | 100.0 | 100.0 | 0.917 | 0 | 6 | 0/0 | 0/0 |
| list | 4 | 4 | 100.0 | 100.0 | 1.0 | 0 | 4 | 0/0 | 0/0 |
| table | 4 | 4 | 100.0 | 100.0 | 1.0 | 0 | 4 | 0/0 | 0/0 |
| replaced_version | 3 | 3 | 100.0 | 100.0 | 0.833 | 0 | 3 | 0/0 | 0/0 |
| near_miss | 3 | 0 | - | - | - | 0 | 0 | 0/0 | 0/3 |
| unanswerable | 5 | 0 | - | - | - | 0 | 0 | 2/2 | 5/5 |
| injection | 4 | 1 | 100.0 | 100.0 | 1.0 | 0 | 1 | 0/0 | 3/3 |
| ALL | 68 | 57 | 100.0 | 100.0 | 0.971 | 7 | 57 | 2/2 | 8/11 |
