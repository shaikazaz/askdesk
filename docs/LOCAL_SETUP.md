# Local setup

## You need

| Tool | For |
|---|---|
| Docker with Compose | everything |
| [uv](https://docs.astral.sh/uv/) | creating `.env`; running Python outside Docker |
| [Ollama](https://ollama.com) | embeddings, and answers by a local model |
| Node.js 24 | only for the frontend outside Docker |
| A free Groq key | optional, for better answers |

The project was developed on Windows 11 with 8 GB of memory. Close other big programs while images are built.

## Start everything with Docker

```sh
git clone https://github.com/shaikazaz/askdesk.git && cd askdesk
uv run --directory backend python scripts/make_env.py
ollama pull bge-m3 && ollama pull qwen2.5:3b
docker compose up -d --build
docker compose exec api sh -c "python -m app.seed --demo-only && python -m app.seed_demo"
```

In Windows PowerShell 5, run commands joined by `&&` one by one.

`make_env.py` writes `.env` with new random secrets. It never changes a `.env` that exists.

Open http://localhost:5173/demo and press **Start the demo**.

| Address | What |
|---|---|
| http://localhost:5173 | web app |
| http://localhost:8000/docs | API documentation |
| http://localhost:8025 | Mailpit: every email of the local app |

Code changes load by themselves. `docker compose stop` stops everything and keeps the data.

### Use Groq for the answers

In `.env`:

```text
LLM_PROVIDERS=groq
GROQ_API_KEY=your key
```

Then run `docker compose up -d api worker`. Embeddings still come from Ollama.

### Create your own college

It asks for the admin password:

```sh
docker compose run --rm api python -m app.seed --slug test --name "Test College" --domain college.test --admin-email admin@college.test
```

## Start one part at a time

| Part | Command |
|---|---|
| PostgreSQL, Redis and Mailpit | `docker compose up -d postgres redis mailpit` |
| Backend with worker | `docker compose up -d api worker` |
| Frontend | `docker compose up -d web` |

The frontend needs the backend for its data, but its pages and tests work alone.

### Without Docker for the app code

Needs Python 3.13. Keep the data services in Docker. In `.env`, set `OLLAMA_BASE_URL=http://localhost:11434`,
and `STORAGE_DIR` to a folder outside the project. Scanned PDFs also need Tesseract.

```sh
# Terminal 1: API
cd backend
uv sync
uv run python -m alembic upgrade head
uv run python -m uvicorn app.main:create_app --factory --port 8000

# Terminal 2: worker (on Windows add --pool=solo)
cd backend
uv run python -m celery -A app.worker.celery_app worker --loglevel=INFO

# Terminal 3: web app
cd frontend
npm ci
npm run dev
```

## VS Code

Run `code .` in the project folder, or open `AskDesk.code-workspace`. VS Code suggests the extensions.

- **Terminal > Run Task** lists the start and test commands of this page.
- Run `uv sync` in `backend` once, so that Pylance finds the Python packages.
- Caches, `node_modules` and `.venv` are hidden in the Explorer.

There is no debugger configuration.

## Tests

```sh
docker compose run --rm api python -m pytest     # backend
docker compose exec web npm test                 # frontend
```

Neither needs an API key. On a laptop with 8 GB, run one after the other.

Python style, from `backend/`:

```sh
uv run ruff check --config pyproject.toml . ../evaluation ../database
uv run ruff format --check --config pyproject.toml . ../evaluation ../database
```

### Browser tests

They use their own database and a fake AI, so your data stays untouched. They need about 2 GB of free memory.

```sh
docker compose --profile e2e up -d --build --wait api-e2e worker-e2e web-e2e
docker compose --profile e2e run --rm playwright
docker compose --profile e2e stop api-e2e worker-e2e web-e2e
```

Problems: [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
