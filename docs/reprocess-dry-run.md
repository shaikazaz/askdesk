# Reprocess dry run (9C2 parsing fixes), saved in 9G

9C2 fixed four parsing bugs. Documents processed BEFORE those fixes still have chunks made the
old way until they are processed again ("Reprocess" on a published document, admins only,
audited; the document stays published and nothing is shown half-done):

- **DO1:** a short bold line with a date or amount ("Last date for fee payment: 20 March 2026")
  became a section heading and vanished from the text the AI reads; now it stays content.
- **DO2:** an OCR line that is only a date was deleted; now it is kept.
- **DO3:** the OCR letterhead filter grouped lines by their letters only, so "Date: 12.03.2026"
  and "Date: 18.04.2026" looked the same and were removed on scans of 3+ pages; lines with dates
  or amounts are never grouped now.
- **DO7:** a scan with a tiny text layer (a page number, "Scanned with ...") was never OCR'd;
  now such pages are.

- **D80 (2026-12-22):** the rows and later parts of a table now carry the table's title ("Even
  Semester - AY 2026-27"). This changes documents whose tables have a title, so the list below (made
  before it) is too short: reprocess all published documents.

## What reprocessing would change in the pilot workspace (dry run, 17 Dec 2026)

Made by a one-off comparison in 9C2 (the new parser's chunks against the stored ones; nothing
written). Of 27 published pilot documents, 6 would change; 21 would stay the same.

To reprocess (in place, they stay published and searchable; audited): one document with
"Reprocess" on its page, or all published documents of the pilot with
`docker compose exec api python -m app.reprocess --workspace cse --status published --wait`
(the 21 unchanged ones simply get the same chunks again).
Titles are shortened here to date, type and number (the pilot's documents stay private; the
full list is in `private/review/reprocess-dry-run-full.txt`).

| Document | Chunks before -> after | New or changed chunks | Chunks gone |
|---|---|---|---|
| 2026-11-23 Notification 63 | 3 -> 3 | 1 | 1 |
| 2026-12-06 Circular 13 | 2 -> 2 | 1 | 1 |
| 2026-12-09 Circular 14 | 10 -> 10 | 1 | 1 |
| 2026-12-11 Circular 15 | 12 -> 13 | 2 | 1 |
| 2026-12-14 Notification 64 | 6 -> 6 | 1 | 1 |
| 2026-12-15 Circular 16 | 3 -> 3 | 1 | 1 |

## Decision for the owner (🔔)

Reprocess these 6 documents, or leave them. Reprocessing makes their dates and amounts findable
as the fixes intend; the risk is small (the old chunks are replaced in one transaction and the
change is audited). Verified answers that cite a reprocessed document keep working (their
source document is the same). This is on the 🔔 list.
