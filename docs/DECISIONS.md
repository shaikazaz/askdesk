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
