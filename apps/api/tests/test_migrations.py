"""Migrations apply to an empty database, match the models, and roll back cleanly."""

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.models import Base
from tests.conftest import (
    TEST_DATABASE_URL,
    drop_database,
    recreate_database,
    run_downgrade,
    run_upgrade,
)

EXPECTED_TABLES = {
    "workspaces",
    "users",
    "refresh_tokens",
    "user_sessions",
    "backup_codes",
    "email_tokens",
    "documents",
    "chunks",
    "search_terms",
    "glossary_terms",
    "review_batches",
    "conversations",
    "messages",
    "feedback",
    "escalations",
    "verified_answers",
    "verified_answer_sources",
    "feature_flags",
    "audit_logs",
}

MIGRATION_DB_URL = (
    make_url(TEST_DATABASE_URL)
    .set(database=f"{make_url(TEST_DATABASE_URL).database}_migrations")
    .render_as_string(hide_password=False)
)


async def _tables(conn) -> set[str]:
    rows = await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    return {r[0] for r in rows} - {"alembic_version"}


@pytest.fixture
async def empty_db_engine():
    await recreate_database(MIGRATION_DB_URL)
    engine = create_async_engine(MIGRATION_DB_URL, poolclass=NullPool)
    yield engine
    await engine.dispose()
    await drop_database(MIGRATION_DB_URL)


async def test_upgrade_downgrade_upgrade_on_empty_database(empty_db_engine):
    async with empty_db_engine.begin() as conn:
        assert await _tables(conn) == set()
        await conn.run_sync(run_upgrade)
        assert await _tables(conn) == EXPECTED_TABLES
        ext = await conn.scalar(text("SELECT count(*) FROM pg_extension WHERE extname='vector'"))
        assert ext == 1

        await conn.run_sync(run_downgrade)
        assert await _tables(conn) == set()
        ext = await conn.scalar(text("SELECT count(*) FROM pg_extension WHERE extname='vector'"))
        assert ext == 0

        await conn.run_sync(run_upgrade)
        assert await _tables(conn) == EXPECTED_TABLES


async def test_0010_keeps_active_logins(empty_db_engine):
    """Users who are logged in during the upgrade keep their session: each active refresh
    family gets a device row (revoked and expired ones don't)."""
    async with empty_db_engine.begin() as conn:
        await conn.run_sync(run_upgrade, "0009")
        await conn.execute(
            text(
                "INSERT INTO workspaces (id, slug, name) VALUES "
                "('00000000-0000-0000-0000-0000000000aa', 'm10', 'M10')"
            )
        )
        await conn.execute(
            text(
                "INSERT INTO users (id, workspace_id, email) VALUES "
                "('00000000-0000-0000-0000-0000000000bb', "
                "'00000000-0000-0000-0000-0000000000aa', 'a@m10.edu')"
            )
        )
        insert = text(
            "INSERT INTO refresh_tokens (workspace_id, user_id, family_id, token_hash,"
            " expires_at, revoked_at) VALUES ('00000000-0000-0000-0000-0000000000aa',"
            " '00000000-0000-0000-0000-0000000000bb', CAST(:family AS uuid), :token,"
            " now() + make_interval(days => :days), CASE WHEN :revoked THEN now() END)"
        )
        for family, token, revoked, days in (
            ("1", "t1", False, 5),  # active
            ("2", "t2", True, 5),  # logged out
            ("3", "t3", False, -1),  # expired
        ):
            await conn.execute(
                insert,
                {
                    "family": f"00000000-0000-0000-0000-00000000000{family}",
                    "token": token,
                    "days": days,
                    "revoked": revoked,
                },
            )
        await conn.run_sync(run_upgrade, "0010")
        rows = (await conn.execute(text("SELECT id::text, browser FROM user_sessions"))).all()
    assert rows == [("00000000-0000-0000-0000-000000000001", "Unknown browser")]


async def test_migrations_match_the_models(db_engine):
    def diff(sync_conn):
        # 9C2 QA6: server defaults too (a default only in the model, or only in the
        # database, was invisible before)
        context = MigrationContext.configure(
            sync_conn, opts={"compare_type": True, "compare_server_default": True}
        )
        return compare_metadata(context, Base.metadata)

    async with db_engine.connect() as conn:
        assert await conn.run_sync(diff) == []


async def test_search_indexes_exist(db_engine):
    async with db_engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'")
        )
        indexes = dict(rows.all())
    assert "USING hnsw (embedding vector_cosine_ops)" in indexes["ix_chunks_embedding_hnsw"]
    assert "USING gin (tsv)" in indexes["ix_chunks_tsv_gin"]
    assert "USING hnsw" in indexes["ix_verified_answers_question_embedding_hnsw"]


async def test_chunk_embedding_is_vector_1024_and_tsv_is_generated(db_engine):
    async with db_engine.connect() as conn:
        emb_type = await conn.scalar(
            text(
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid = 'chunks'::regclass AND attname = 'embedding'"
            )
        )
        generated = await conn.scalar(
            text(
                "SELECT is_generated FROM information_schema.columns "
                "WHERE table_name = 'chunks' AND column_name = 'tsv'"
            )
        )
    assert emb_type == "vector(1024)"
    assert generated == "ALWAYS"


def test_every_table_except_workspaces_has_workspace_id():
    for name, table in Base.metadata.tables.items():
        if name == "workspaces":
            continue
        col = table.columns.get("workspace_id")
        assert col is not None, f"{name} has no workspace_id"
        assert not col.nullable, f"{name}.workspace_id must be NOT NULL"
        targets = {fk.column.table.name for fk in col.foreign_keys}
        assert targets == {"workspaces"}, f"{name}.workspace_id must reference workspaces"
