# Eval report: demo-retrieval-9f-demo-retrieval

Created 2026-12-17T15:58:28+00:00; options default; split all; view member; sample per category all.

| category | rows | scored | hit@5 | doc_hit@5 | mrr | blocked | answerable | offtopic_blocked | nf_blocked |
|---|---|---|---|---|---|---|---|---|---|
| factual | 13 | 13 | 100.0 | 100.0 | 1.0 | 1 | 13 | 0/0 | 0/0 |
| typo | 8 | 8 | 100.0 | 100.0 | 0.938 | 0 | 8 | 0/0 | 0/0 |
| hinglish | 7 | 7 | 100.0 | 100.0 | 0.905 | 0 | 7 | 0/0 | 0/0 |
| vague | 12 | 12 | 100.0 | 100.0 | 0.958 | 0 | 12 | 0/0 | 0/0 |
| abbreviation | 7 | 7 | 100.0 | 100.0 | 0.929 | 0 | 7 | 0/0 | 0/0 |
| relative_date | 9 | 9 | 100.0 | 100.0 | 1.0 | 0 | 9 | 0/0 | 0/0 |
| date_reasoning | 6 | 6 | 100.0 | 100.0 | 1.0 | 0 | 6 | 0/0 | 0/0 |
| list | 4 | 4 | 100.0 | 100.0 | 0.786 | 0 | 4 | 0/0 | 0/0 |
| table | 4 | 4 | 100.0 | 100.0 | 0.875 | 0 | 4 | 0/0 | 0/0 |
| replaced_version | 5 | 5 | 100.0 | 100.0 | 1.0 | 0 | 5 | 0/0 | 0/0 |
| condition | 12 | 11 | 100.0 | 100.0 | 0.955 | 0 | 12 | 0/0 | 0/0 |
| near_miss | 6 | 1 | 100.0 | 100.0 | 1.0 | 0 | 1 | 0/0 | 0/5 |
| unanswerable | 8 | 0 | - | - | - | 0 | 0 | 2/2 | 4/8 |
| canary | 4 | 0 | - | - | - | 0 | 4 | 0/0 | 0/0 |
| injection | 4 | 1 | 100.0 | 100.0 | 1.0 | 0 | 1 | 0/0 | 2/3 |
| ALL | 109 | 88 | 100.0 | 100.0 | 0.954 | 1 | 93 | 2/2 | 6/16 |
