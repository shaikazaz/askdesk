# AskDesk Decisions

Choices already made. Change one only after asking the owner.

| # | Decision | Why |
|---|----------|-----|
| D1 | Free stack only. Warn before anything could cost money. | Student project with no budget. |
| D2 | Frontend: React + Vite + TypeScript. | Fast dev server, common, free. |
| D3 | Web app works on phone and PC and is installable (web manifest + icons). | Students mostly use phones. |
| D4 | LLM order: Ollama locally (chat `qwen2.5:3b`, judge `llama3.2:3b`), then Groq free tier, then Gemini free tier only for public demo data. | Free; private data stays off Gemini. Judge differs from chat model to reduce self-bias. |
| D5 | Embeddings: `bge-m3` through Ollama, 1024 dimensions. | Free, multilingual, runs locally. |
| D6 | Citations use `[S#]` markers, parsed and checked by our code. | Simple and testable. |
| D7 | Hosting: Azure for Students VM + DuckDNS domain. | Free credit and free subdomain. |
| D8 | One production environment (no staging). | Keeps cost and work low. |
| D9 | Docker images are built on the server (no registry). | Free; no registry account needed. |
| D10 | Laptop has 8 GB RAM: no extra containers, one chat model loaded at a time. | Avoid running out of memory. |
| D11 | (Owner approved 2026-12-16.) Verified-answer matching (SPEC F3): bge-m3 cosine similarity >= **0.965** (`VERIFIED_MATCH_MIN_SIMILARITY`) AND both questions contain the same numbers (digits, number words and ordinals: "sixth" = 6). The 5 nearest approved answers are checked. Default ON per workspace (flag `verified_matching`, admins switch it in `PUT /admin/feature-flags/verified_matching`). | Tuned 2026-12-16 on 20 pairs from the pilot documents (`apps/api/tests/data/verified_match_pairs.json`, `scripts/tune_verified_match.py`): the 12 near-miss pairs score 0.762-0.946 (highest: "closed on 3 vs 4 November" 0.946, "AY 2025-26 vs 2026-27" 0.942, "DBMS exam vs DBMS lab exam" 0.940); the 7 near-identical rewordings score 0.983-0.999. 0.965 sits in the gap; the number check also stops longer near-misses that differ only by a date or year. A different sentence ("List of holidays in 2026", 0.855) goes to normal search. 0 wrong decisions. |
| D12 | (Owner approved 2026-12-16.) Verified answers (SPEC F2, F4): an edit is a new revision (same group) that needs approval again; the approved revision is served until then. Re-approving a needs_review answer follows the same rule (not by its proposer) and moves each source to the published version of its document (or the approver picks sources). An answer needs at least one visible source to be served. A knowledge gap is never served; it closes when an answer for it is approved or when staff close it. | Keeps the four-eyes rule on every text that is served without the LLM, and never serves an answer whose documents changed until a person has checked it. |

## Prompt 8A: smart search (SPEC D5-D13)
Numbers in this section use the SPEC ids (D5 here = SPEC D5, not decision D5 above). Each feature is kept only if the eval scores go up, or stay equal while a category improves. Retrieval scores: hit@5 and MRR@10 (no LLM). Answer scores: correct answer and right page (Groq).

| SPEC | Decision | Before → after |
|------|----------|----------------|
| BASE | Eval sets: dev 68 rows (demo, member view), pilot 96 rows (real documents, staff view with drafts because 12 of 22 are still drafts). Answer scores use a fixed sample (first 3 rows per category) because Groq's free tier allows 100 requests/day per model. | Retrieval baseline: dev hit@5 100, MRR 0.991, 10 of 57 answerable blocked by the weak gate; pilot hit@5 90.1, MRR 0.769, 9 of 81 blocked; off-topic blocked 2/2 in both. |
| D5 | Keep. OR fallback when no chunk has every word; a chunk needs at least half of the words (Hinglish filler words dropped); the OR list only opens the weak-search gate (RRF weight 0) and needs a vector match >= 0.40. | Pilot: hit@5 90.1 → 90.1, MRR 0.769 → 0.769, blocked 9 → 3; dev blocked 10 → 7; off-topic still blocked 2/2. Tried: plain OR at full weight: pilot hit@5 84.0, MRR 0.687 (noise from one-word matches); half-the-words at weight 1.0: 88.9 / 0.744; weight 0.5: 90.1 / 0.749. |
| D7 | Keep. pg_trgm + Levenshtein against a vocabulary of member-visible chunks (published, everyone): 5+ letter words not in the vocabulary (not stop words, no same-stem form) become the closest word with the same first letter, 1 edit (2 for 7+ letters) and trigram similarity >= 0.45. The corrected question is searched as an extra query (RRF merge). | Pilot: hit@5 90.1 → 90.1, MRR 0.769 → 0.769, blocked 3 → 1 (typo 1 → 0: "convacation ceremoney", "holyday"); dev unchanged (its typo rows were already found). A first version without the stop-word, stem and similarity rules made 23 needless changes ("there" → "theme", "Milad" → "mild") and lowered MRR to 0.768. |
