# Troubleshooting

Look at the log first: `docker compose logs --tail 50 api` (or `worker`, `web`).

## Starting

| What you see | Reason | What to do |
|---|---|---|
| `Run backend/scripts/make_env.py to create .env` | no `.env` | `uv run --directory backend python scripts/make_env.py` |
| the API stops at once and names a setting | a required value is missing or wrong in `.env` | compare it with `.env.example` |
| port 5173, 8000, 5432 or 6379 is in use | another program or an old container | `docker ps`, then stop the other one |
| containers that start and stop again, "Cannot allocate memory" | too little memory | close programs, or start only `api`, `postgres`, `redis` and `web` |
| certificate errors while an image is built | an antivirus program opens HTTPS connections | [infrastructure/certs/README.md](../infrastructure/certs/README.md) |
| `api` is "unhealthy" with error 503, but the log shows no crash | the API runs older code than the files on the disk | `docker compose restart api` |

After the folders were moved (December 2026), an older checkout needs new containers once:

```sh
docker compose up -d --build
```

The data stays: it is in named volumes. Delete `backend/.venv` and run `uv sync` in `backend` if Python cannot find its
packages outside Docker.

## Documents

| What you see | Reason | What to do |
|---|---|---|
| stays on "Processing" | the worker is not running, or it is busy with a long file | `docker compose ps worker`, then `docker compose logs --tail 50 worker` |
| "The embedding service (Ollama) could not be reached" | Ollama is off or not reachable from Docker | see below |
| "Too little text was found" | a blank or very poor scan | use a better scan |
| cannot be published | personal data was found | look at it in the app and confirm it |
| students cannot find it | it is still a draft, or visible to staff only | publish it, check the visibility |

**Ollama on Windows:** set the environment variable `OLLAMA_HOST=0.0.0.0`, restart Ollama, and allow it in the Windows
firewall for private networks only. Check that `ollama list` shows `bge-m3`.

## Answers

| What you see | Reason | What to do |
|---|---|---|
| a message about the daily limit or the limit per minute | Groq's free plan | wait; the message names the time when Groq gave one |
| "not found", but the document has it | the search or the check refused it | staff: "Check an answer" shows every step |
| a wrong or incomplete answer | see the known limits in [RAG_PIPELINE.md](RAG_PIPELINE.md#known-limits) | open the source and compare |
| weak answers | the small local model | use Groq |

`docker compose exec api python -m app.trace_document FILE.pdf` shows how a file was read. The file must be inside the
container, for example `/demo_docs/exam-rules-2026.pdf`.

## Login

- Verification and reset emails of the local app are in Mailpit: http://localhost:8025.
- Too many wrong passwords lock the login for some minutes (`LOCKOUT_MINUTES`).
- To open the app from a phone in the same Wi-Fi, set `WEB_BIND=0.0.0.0` and `COOKIE_SECURE=false` in `.env`.

## Tests

- 40 or so skipped backend tests are normal in Docker. They need files that are not in the container, and run in CI.
- Tests that stop without a message: usually too little memory. Run single files.
