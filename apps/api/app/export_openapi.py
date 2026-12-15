"""Write the API's OpenAPI schema to a file without starting the server.

Usage (from apps/api):  python -m app.export_openapi [--out openapi.json]
In Docker:              docker compose run --rm api python -m app.export_openapi

The schema does not depend on real settings, so placeholder values are used: no .env,
database or Redis is needed. The web app generates its API types from this file.
"""

import argparse
import json
from pathlib import Path

from app.core.config import Settings
from app.main import create_app

DEFAULT_OUT = Path(__file__).resolve().parents[1] / "openapi.json"

_PLACEHOLDER_SETTINGS = {
    "ENV": "development",
    "LOG_LEVEL": "WARNING",
    "DATABASE_URL": "postgresql+asyncpg://schema:export@localhost:5432/unused",
    "REDIS_URL": "redis://localhost:6379/0",
    "JWT_SECRET": "schema-export-placeholder-not-a-secret",
    "LLM_PROVIDERS": "ollama",
}


def build_schema() -> dict:
    settings = Settings(_env_file=None, **_PLACEHOLDER_SETTINGS)  # type: ignore[arg-type]
    return create_app(settings).openapi()


def render(schema: dict) -> str:
    return json.dumps(schema, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export the OpenAPI schema.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    args.out.write_text(render(build_schema()), encoding="utf-8", newline="\n")
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
