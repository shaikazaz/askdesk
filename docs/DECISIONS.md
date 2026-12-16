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
