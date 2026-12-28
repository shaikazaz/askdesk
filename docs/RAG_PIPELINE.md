# The RAG pipeline

RAG means: search the documents first, then let an AI write the answer from what was found. This page
follows one PDF from the upload to a checked answer, and names the file for every step.

The code is in `backend/app/services/rag/`. Paths below start there, unless they start with `app/`.

```mermaid
flowchart TD
  subgraph Document [A document, once]
    U[Upload] --> C1[Check the file]
    C1 --> X[Extract text, tables, pages<br/>OCR for scans]
    X --> PII[Look for personal data]
    PII --> CH[Cut into chunks]
    CH --> EM[Embed with bge-m3]
    EM --> DR[Draft]
    DR -->|staff publish| DB[(PostgreSQL<br/>text, vectors, pages)]
  end
  subgraph Question [A question, every time]
    Q[Question] --> P[Mask personal data<br/>complete a follow-up]
    P --> S[Vector search + keyword search<br/>permission filter, rank fusion]
    S --> W{Close enough?}
    W -->|no| NF[Not found]
    W -->|yes| CX[Choose what the AI reads]
    CX --> G[One AI call, sources marked]
    G --> K[Python calculates and checks<br/>every sentence]
    K -->|something is left| A[Answer with sources]
    K -->|nothing is left| NF
  end
  DB --> S
```

## Part 1: from a file to searchable text

This part runs in the Celery worker (`app/tasks/ingest.py`). `ingestion/ingest.py` calls the steps in order.

| # | Step | File | Goes in | Comes out |
|---|---|---|---|---|
| 1 | Upload | `app/api/documents.py` | PDF or DOCX | a document in "processing" |
| 2 | File check | `app/services/documents/files.py` | bytes | type, size, page count, checksum; or a refusal |
| 3 | Storage | `app/services/documents/storage.py` | bytes | a file under a random name |
| 4 | Extraction | `extraction/parsing.py`, `layout.py`, `grid.py`, `ocr.py` | bytes | text blocks with page and heading |
| 5 | Reading check | `extraction/quality.py` | page text | a status for every page |
| 6 | Personal data | `preprocessing/pii.py` | text | masked examples; staff must confirm |
| 7 | Chunking | `chunking/chunking.py` | blocks | pieces of about 400 tokens |
| 8 | Embedding | `app/providers/ollama.py` | texts | vectors with 1,024 numbers |
| 9 | Saving | `ingestion/ingest.py` | chunks, vectors | rows in `chunks`, status "draft" |
| 10 | Publishing | `app/services/documents/publishing.py` | a draft | the document that students can search |

Details that matter:

- **Cleaning** is part of extraction. Repeated headers and page numbers go, words cut at a line end are
  joined, and columns are read in the right order.
- **A table row** is stored as `Event: ..., Date: ..., Day: ...`, with its column names and the title of its
  table. So one row makes sense alone.
- **A chunk never mixes pages or sections.** The one exception is a sentence that crosses a page break: it
  stands complete on both pages.
- **What is embedded** is title, date and heading, followed by the text.
- **A failure** leaves the document "failed" with a reason that staff can read.

### Metadata

| Kept with a document | Kept with a chunk |
|---|---|
| title, date, category, department | page |
| who it is for (programme, year, level) | section heading |
| version, and which document it amends | position in the document |
| status and visibility | whether the text came from OCR |

## Part 2: from a question to an answer

`POST /ask` is in `app/api/ask.py`. `generation/answer.py` runs the steps; its first lines list them.

| # | Step | File |
|---|---|---|
| 1 | Mask phone numbers, emails and roll numbers | `preprocessing/pii.py` |
| 2 | Fixed reply for "my marks", "my fees" | `query/personal_records.py` |
| 3 | Turn a follow-up into a full question | `query/rewrite.py` |
| 4 | Use an answer that staff approved, if the question is nearly the same | `retrieval/verified.py` |
| 5 | Work out "tomorrow", abbreviations, spelling | `query/dates.py`, `glossary.py`, `vocabulary.py` |
| 6 | Split into parts and find named documents | `query/focus.py` |
| 7 | Search | `retrieval/retrieve.py`, `search.py` |
| 8 | Choose what the AI reads | `context/reading.py`, `row_filter.py`, `context.py` |
| 9 | One AI call | `generation/prompts.py`, `prompts/`, `app/providers/` |
| 10 | Calculate | `generation/calculate.py` |
| 11 | Check every sentence | `citations/citations.py`, `grounding/grounding.py`, `datecheck.py` |
| 12 | Add forgotten table rows | `generation/table_answers.py` |
| 13 | Say what was not read | `context/coverage.py` |
| 14 | Save, and send the final answer | `generation/answer_record.py` |

### Search

Two searches run through the same permission filter:

- by meaning: distance between vectors (pgvector), best 40;
- by words: PostgreSQL full-text search, best 40.

Reciprocal Rank Fusion joins them: a chunk gets `1 / (60 + rank)` from each list it is in. The best 8 are the
hits. The whole joined list goes on to step 8.

**Reranking by the AI** exists in `reranking/rerank.py`, but it is off (`LLM_RERANK`).

### What the AI reads

A short document is read completely. Of a long one, the AI gets the closest pieces and table rows. The limit is
`CONTEXT_TOKEN_BUDGET`, 3,800 tokens, so that a request fits Groq's free plan. Each source has a label:

```text
[S1] Academic Calendar 2026-27 · 2026-11-20 · page 3
```

### Generation

The main model is `openai/gpt-oss-20b` on Groq; a local Ollama model works too. Prompts are text files with a
version number (`prompts/answer_v11.txt`), and the version is saved with every answer. A complete question costs one
AI call. The AI does not calculate: it writes a tag such as `{{days: 2026-08-03, 2026-11-30}}`, and Python fills it in.

### Grounding: the check after the AI

Each sentence must pass:

1. it has a source, and that source exists;
2. its numbers and dates are in the source;
3. codes in capitals, such as grades, are in the source;
4. it shares enough words with the source;
5. a date belongs to the right table row, department and semester.

A failed sentence is removed, or replaced by a quote of the source. The browser first shows a preview, then
the checked text.

### Page numbers in citations

`[S1]` points to a chunk, and every chunk knows its page. So the page comes from the database, never from the AI. A
click opens that page (`app/api/sources.py`).

### When the evidence is not enough

AskDesk says "not found" and shows the closest documents in three cases:

- the search found nothing close enough. No AI call is made;
- the AI answered `NOT_FOUND`;
- no sentence passed the check.

If the AI itself fails, the student sees the reason: daily limit, limit per minute, timeout or not reachable.

### Amended documents

- **A new version** is uploaded to the same document. When staff publish it, the old one becomes "replaced", and no
  search finds it any more.
- **Two editions published side by side:** the older one leaves the ranking, unless the question is about it
  (`retrieval/editions.py`).
- **A circular that changes a part:** staff link it to the document it amends. Both stay searchable.
- When an answer says that one cited document changed another, the source shows "Changed by ..."
  (`grounding/freshness.py`).

Editions and links depend on the titles and on what staff enter. AskDesk does not find every change alone.

## Known limits

- **The check compares words, numbers and codes, not meaning.** A wrong statement that uses the right words can
  pass. An example from tests with a real rulebook: reasons for one grade were given as reasons for another.
- **An answer can leave out a condition.** Some answers about the FF re-examination omitted its weightage rule.
  AskDesk completes lists from tables, but not every rule in running text.
- The same question can get a differently worded answer.
- Poor scans, handwriting and unusual tables are the hardest to read. OCR is set to English.
- In long documents, the AI reads only the closest parts. The answer says so when a question asks for "every ...".
- Groq's free plan limits requests and tokens.

Results: [EVALUATION.md](EVALUATION.md).

## Look at it yourself

| Tool | Shows |
|---|---|
| `python -m app.trace_document FILE.pdf` (in the api container) | how a file was read, without AI |
| "Check an answer" in the web app, for staff | every step behind one answer |
