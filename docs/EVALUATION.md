# Evaluation

How the answers of AskDesk were measured, and what the numbers do and don't say.

**Read the numbers one by one.** Each row below is a separate run: other questions, other documents, often another
model and another version of the code. They must not be added up or averaged, and none of them is "the accuracy of
AskDesk". There are no real users yet.

## Results on answers

| Date | Questions about | Correct | Share | Kind |
|---|---|---|---|---|
| 2026-12-23 | random fictional PDFs, seeds 12 and 13 | 38 of 38 | 100% | **development sample**: used while the code was being fixed |
| 2026-12-23 | random fictional PDFs, seeds 21 and 22 | 23 of 24 | 95.8% | unseen PDFs: first run on these seeds |
| 2026-12-23 | real college documents | 14 of 16 | 87.5% | real documents; the set has 38 questions and stopped at Groq's daily limit |
| 2026-12-27 | two sets of new questions | 29 of 35 | 82.9% | first try after the pipeline was simplified |
| December 2026 | one academic calendar, benchmark | 17 of 20 | 85.0% | scored by hand by the author |
| December 2026 | one academic calendar, regression | 5 of 6 | 83.3% | scored by hand by the author |

### How each one was measured

| Result | Model on Groq | Scored by | Evidence |
|---|---|---|---|
| 38 of 38 | `gpt-oss-120b` (19), `qwen3.8-27b` (19) | script | [seed 12](../evaluation/reports/anypdf-12-answer-v8-120b.md), [seed 13](../evaluation/reports/anypdf-13-answer-v8-qwen.md) |
| 23 of 24 | `gpt-oss-20b` (12), `qwen3.8-27b` (12) | script | [seed 21](../evaluation/reports/anypdf-21-answer-v8-20b.md), [seed 22](../evaluation/reports/anypdf-22-answer-v8-qwen.md) |
| 14 of 16 | `gpt-oss-120b` | script | private report, checked on 2026-12-29; not published because the documents are private |
| 29 of 35 | `gpt-oss-20b` | script | `STATUS.md`, D100 |
| 17 of 20, 5 of 6 | not recorded here | author | the document is not published |

What limits them:

- **38 of 38 proves little about new documents.** The code was improved with these PDFs in view.
- **Unseen here means unseen PDFs, not unseen kinds.** Seeds 21 and 22 use the same nine kinds of documents as the
  others, with new facts and layouts. The one miss was a number in a chart.
- **14 of 16 stopped early,** so 22 of the 38 questions were not asked in this run. The set had been used for fixes
  the day before.
- All sets are small. One question more or less changes the share by 3 to 17 points.
- **They were made with earlier versions.** The default model today is `gpt-oss-20b`, and the prompt has changed
  since. The 20-question benchmark has not been run again after D106 and D107.

## Results on the demo documents

| What | Result | Report |
|---|---|---|
| Search, 109 questions, 88 of them scored | right page in the first 5: 100%; MRR 0.954 | [report](../evaluation/reports/demo-retrieval-9f-demo-retrieval.md) |
| Answers, `gpt-oss-120b`, test questions | 88.9% of 9 | [report](../evaluation/reports/demo-answer-8b-test-new-v4-120b.md) |
| Answers, local `qwen2.5:3b`, development questions | 55.1% of 69 | [report](../evaluation/reports/demo-answer-9g-after2-v4.md) |

The demo documents are short and fictional, so search is easy there.

## Known wrong answers

Scores hide what kind of mistake was made. Tests with a real 52-page rulebook showed these:

- answers about the FF re-examination left out its weightage rule;
- reasons for one grade were given as reasons for another. The words were in the source, so the check passed.

## How grading works

1. **By script** (`evaluation/scripts/grading.py`). A question lists what the answer must contain, what it must not
   contain, and the right document and page. For a question without an answer in the documents, "not found" is right.
2. **By hand** (`handgrade.py`), for the test questions of a set.
3. **By a second model** (`judge.py`), for development questions only.

A script can call a right answer wrong when it uses other words, and the reverse.

## Development and test questions

- `*_dev.jsonl`: may be used while fixing.
- `*_test.jsonl`: frozen. Their checksum is in `evaluation/datasets/frozen.json`, and the runner refuses a changed file.
- Random PDFs (`anypdf`): fix with some seeds, then measure with a seed that nobody has looked at.

A question that was used for a fix is no longer unseen.

## Run it

```sh
# search only: no AI answers, but Ollama must run for the embeddings
docker compose run --rm api python -m evaluation.scripts.run --set demo --label my-run

# with answers from Groq; uses your daily limit
docker compose run --rm api python -m evaluation.scripts.run --set demo --split test --mode answer --llm groq --label my-run
```

The report is written to `evaluation/reports/`. All commands: [evaluation/README.md](../evaluation/README.md).

Never add real college documents, student questions or reports about them to this folder.
