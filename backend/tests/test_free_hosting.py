"""The public demo on free hosting: Cloudflare embeddings, settings, start-up, retention."""

import asyncio
import hashlib
import json
from pathlib import Path

import httpx
import pytest
import yaml
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import asyncpg_url
from app.demo_server import is_complete, restore_files, set_public_address
from app.models import Document, Workspace
from app.providers.base import EmbeddingError, EmbeddingUnavailable
from app.providers.cloudflare import CloudflareEmbedder
from app.providers.factory import get_embedder
from app.providers.fakes import FakeEmbedder
from app.seed import SeedInput, run_seed
from app.seed_demo import load_manifest, run_seed_demo
from app.services import retention_loop
from app.services.documents.storage import DiskStorage
from app.services.mail import NoMailer, make_mailer
from tests.test_production_guard import prod

DIM = 1024
ACCOUNT = "0123456789abcdef" * 2
CF = {
    "EMBED_PROVIDER": "cloudflare",
    "CLOUDFLARE_ACCOUNT_ID": ACCOUNT,
    "CLOUDFLARE_API_TOKEN": "test-only-token",
}
ROOT = Path(__file__).resolve().parents[2]
DEMO_DOCS = next(
    (p for p in (ROOT / "database/seeds/demo_docs", Path("/demo_docs")) if p.is_dir()), None
)


def embedder(handler) -> CloudflareEmbedder:
    return CloudflareEmbedder(
        account_id=ACCOUNT,
        api_token="test-only-token",
        model="@cf/baai/bge-m3",
        dim=DIM,
        batch_size=2,
        transport=httpx.MockTransport(handler),
    )


async def test_cloudflare_batches_in_order_with_the_token_in_the_header():
    calls = []

    def handler(request):
        texts = json.loads(request.content)["text"]
        calls.append(texts)
        assert request.headers["authorization"] == "Bearer test-only-token"
        assert str(request.url).endswith(f"/accounts/{ACCOUNT}/ai/run/@cf/baai/bge-m3")
        data = [[float(ord(t))] * DIM for t in texts]
        return httpx.Response(200, json={"success": True, "result": {"data": data}})

    vectors = await embedder(handler).embed(["a", "b", "c"])
    assert calls == [["a", "b"], ["c"]]
    assert [v[0] for v in vectors] == [97.0, 98.0, 99.0]


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_cloudflare_busy_or_used_up_is_unavailable(status):
    with pytest.raises(EmbeddingUnavailable):
        await embedder(lambda r: httpx.Response(status)).embed(["a"])


async def test_cloudflare_network_error_is_unavailable():
    def handler(request):
        raise httpx.ConnectTimeout("slow")

    with pytest.raises(EmbeddingUnavailable):
        await embedder(handler).embed(["a"])


async def test_cloudflare_refusal_is_permanent_and_repeats_nothing():
    reply = httpx.Response(401, text=f"secret text {ACCOUNT}")
    with pytest.raises(EmbeddingError) as info:
        await embedder(lambda r: reply).embed(["a"])
    assert not isinstance(info.value, EmbeddingUnavailable)
    assert "secret" not in str(info.value) and ACCOUNT not in str(info.value)


@pytest.mark.parametrize(
    "body",
    [
        {"success": False},
        {"result": None},
        {"result": {"data": []}},
        {"result": {"data": [[0.1] * 768]}},
        [],
    ],
)
async def test_cloudflare_bad_replies_are_errors(body):
    with pytest.raises(EmbeddingError):
        await embedder(lambda r: httpx.Response(200, json=body)).embed(["a"])


def test_production_accepts_cloudflare_for_the_demo_and_hides_the_token():
    settings = prod(**CF)
    assert isinstance(get_embedder(settings), CloudflareEmbedder)
    assert "test-only-token" not in repr(settings)


@pytest.mark.parametrize(
    "change",
    [
        {"CLOUDFLARE_ACCOUNT_ID": ""},
        {"CLOUDFLARE_ACCOUNT_ID": "../../other"},
        {"CLOUDFLARE_API_TOKEN": ""},
        {"ALLOW_PRIVATE_WORKSPACES": "true"},  # private text must not go to Cloudflare
    ],
)
def test_production_refuses_a_wrong_cloudflare_setup(change):
    with pytest.raises(ValidationError):
        prod(**{**CF, **change})


async def test_no_email_is_only_for_the_demo():
    settings = prod(EMAIL_PROVIDER="none", SMTP_USER="", SMTP_PASSWORD="")
    mailer = make_mailer(settings)
    assert isinstance(mailer, NoMailer)
    with pytest.raises(ValidationError, match="only for the public demo"):
        prod(EMAIL_PROVIDER="none", ALLOW_PRIVATE_WORKSPACES="true")


def test_hosted_database_address_is_converted():
    got = asyncpg_url("postgresql://u:p%40ss@db.example/x?sslmode=require&channel_binding=require")
    assert got == "postgresql+asyncpg://u:p%40ss@db.example/x?ssl=require"
    same = "postgresql+asyncpg://u:p@db/x"
    assert asyncpg_url(same) == same


def test_plain_base64_2fa_key_works_and_a_short_one_does_not():
    key = prod(TOTP_ENCRYPTION_KEY="+/" * 21 + "+=").TOTP_ENCRYPTION_KEY.get_secret_value()
    assert key == "-_" * 21 + "-="
    with pytest.raises(ValidationError):
        prod(TOTP_ENCRYPTION_KEY="c2hvcnQ=")


def test_public_address_comes_from_the_host_unless_set(monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://demo.example.org")
    monkeypatch.setenv("APP_BASE_URL", "")
    set_public_address()
    import os

    assert os.environ["APP_BASE_URL"] == "https://demo.example.org"
    monkeypatch.setenv("APP_BASE_URL", "https://own.example.org")
    set_public_address()
    assert os.environ["APP_BASE_URL"] == "https://own.example.org"


@pytest.mark.skipif(DEMO_DOCS is None, reason="demo documents not mounted")
async def test_restart_finds_the_demo_complete_and_writes_lost_files(
    db_session, settings, tmp_path
):
    manifest = load_manifest(DEMO_DOCS)
    contents = [(DEMO_DOCS / d.file).read_bytes() for d in manifest.documents]
    files = {hashlib.sha256(c).hexdigest(): c for c in contents}
    slug = "free-demo"
    assert not await is_complete(db_session, slug, manifest, set(files))
    await run_seed(
        db_session, SeedInput("", "", "", "", slug, demo_only=True), lambda: "", demo_only=True
    )
    assert not await is_complete(db_session, slug, manifest, set(files))
    await run_seed_demo(
        db_session,
        folder=DEMO_DOCS,
        workspace_slug=slug,
        storage=DiskStorage(tmp_path / "old"),
        embedder=FakeEmbedder(dim=settings.EMBED_DIM),
        settings=settings,
    )
    assert await is_complete(db_session, slug, manifest, set(files))

    empty = DiskStorage(tmp_path / "new")  # the disk after a restart
    assert await restore_files(db_session, empty, files, slug) == len(files)
    assert await restore_files(db_session, empty, files, slug) == 0
    rows = await db_session.execute(
        select(Document.storage_key, Document.sha256)
        .join(Workspace, Workspace.id == Document.workspace_id)
        .where(Workspace.slug == slug)
    )
    for key, sha256 in rows:
        assert hashlib.sha256(empty.read(key)).hexdigest() == sha256


async def test_retention_loop_repeats_and_survives_a_failure(monkeypatch, settings):
    ran = []

    async def guests(session, settings, now):
        ran.append("guests")
        raise RuntimeError("database asleep")

    async def daily(session, settings, now):
        ran.append("daily")

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr(retention_loop.retention, "guests", guests)
    monkeypatch.setattr(retention_loop.retention, "daily", daily)
    task = asyncio.create_task(retention_loop.retention_loop(Session, settings, 0.01))
    await asyncio.sleep(0.1)
    task.cancel()
    assert ran[:4] == ["guests", "daily", "guests", "daily"]


@pytest.mark.skipif(not (ROOT / "render.yaml").is_file(), reason="repo root not mounted")
def test_render_blueprint_is_free_and_holds_no_secret():
    [service] = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))["services"]
    assert service["plan"] == "free"
    env = {e["key"]: e for e in service["envVars"]}
    for name in ("DATABASE_URL", "REDIS_URL", "GROQ_API_KEY", "CLOUDFLARE_API_TOKEN"):
        assert env[name].get("sync") is False and "value" not in env[name]
    for name in ("JWT_SECRET", "TOTP_ENCRYPTION_KEY"):
        assert env[name].get("generateValue") is True
    # the plain values, with test secrets, are settings the production app accepts
    values = {k: e["value"] for k, e in env.items() if "value" in e}
    assert prod(**{**CF, "SMTP_USER": "", **values}).RETENTION_IN_API is True
