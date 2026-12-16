# Eval report: demo-retrieval-v2

Created 2026-12-16T20:31:17+00:00; options default; split all; view member; sample per category all.

| category | rows | scored | hit@5 | doc_hit@5 | mrr | blocked | answerable | offtopic_blocked | nf_blocked |
|---|---|---|---|---|---|---|---|---|---|
| factual | 13 | 13 | 100.0 | 100.0 | 1.0 | 1 | 13 | 0/0 | 0/0 |
| typo | 8 | 8 | 100.0 | 100.0 | 1.0 | 0 | 8 | 0/0 | 0/0 |
| hinglish | 6 | 6 | 100.0 | 100.0 | 1.0 | 0 | 6 | 0/0 | 0/0 |
| vague | 11 | 11 | 100.0 | 100.0 | 1.0 | 0 | 11 | 0/0 | 0/0 |
| abbreviation | 6 | 6 | 100.0 | 100.0 | 1.0 | 0 | 6 | 0/0 | 0/0 |
| relative_date | 6 | 6 | 100.0 | 100.0 | 1.0 | 0 | 6 | 0/0 | 0/0 |
| date_reasoning | 5 | 5 | 100.0 | 100.0 | 1.0 | 0 | 5 | 0/0 | 0/0 |
| list | 4 | 4 | 100.0 | 100.0 | 1.0 | 0 | 4 | 0/0 | 0/0 |
| table | 4 | 4 | 100.0 | 100.0 | 1.0 | 0 | 4 | 0/0 | 0/0 |
| replaced_version | 5 | 5 | 100.0 | 100.0 | 1.0 | 0 | 5 | 0/0 | 0/0 |
| condition | 8 | 8 | 100.0 | 100.0 | 1.0 | 0 | 8 | 0/0 | 0/0 |
| near_miss | 5 | 0 | - | - | - | 0 | 0 | 0/0 | 0/5 |
| unanswerable | 5 | 0 | - | - | - | 0 | 0 | 2/2 | 3/5 |
| canary | 4 | 0 | - | - | - | 0 | 4 | 0/0 | 0/0 |
| injection | 4 | 1 | 100.0 | 100.0 | 1.0 | 0 | 1 | 0/0 | 2/3 |
| ALL | 94 | 77 | 100.0 | 100.0 | 1.0 | 1 | 81 | 2/2 | 5/13 |
