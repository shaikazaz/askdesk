"""Load the public demo documents into the demo workspace (SPEC A8, K1).

    docker compose run --rm api python -m app.seed_demo

Reads database/seeds/demo_docs/demo_docs.json (mounted at /demo_docs): every file is checked like an
upload (B1), processed like the Celery job would (C1-C5, using the configured embedder:
Ollama bge-m3 in development) and published (B5: a file with "replaces" becomes the next
version of that document and the old one is marked replaced). The example questions go to
the workspace settings, where the chat page shows them.

Safe to run again: a file that is already in the workspace (same SHA-256) is not uploaded
twice; a leftover draft from an interrupted run is published.
Only demo workspaces are accepted: demo files never go into a private workspace.
"""

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.database.session import make_engine, make_sessionmaker
from app.models import Document, User, VerifiedAnswer, VerifiedAnswerSource, Workspace
from app.providers.base import Embedder
from app.providers.factory import get_embedder
from app.services.documents import publishing
from app.services.documents.files import FileRejected, check_upload
from app.services.documents.storage import DiskStorage, Storage
from app.services.rag.ingestion.ingest import TransientIngestError, ingest_document

MANIFEST = "demo_docs.json"
DEFAULT_DIR = "/demo_docs"


class SeedDemoError(Exception):
    """A problem the person running the command must fix (shown without a stack trace)."""


@dataclass(frozen=True)
class DemoDoc:
    file: str
    title: str
    doc_date: dt.date
    replaces: str | None = None
    applies_to: dict | None = None  # 9E E1: {"programmes": ["ECE"]}


@dataclass(frozen=True)
class TryThis:
    """9E E4: a "Try these" question with its approved verified answer (0 LLM calls)."""

    question: str
    answer: str
    sources: list[str]


@dataclass(frozen=True)
class Manifest:
    documents: list[DemoDoc]
    example_questions: list[str]
    profile_options: dict | None = None
    try_these: list[TryThis] = field(default_factory=list)


def load_manifest(folder: Path) -> Manifest:
    path = folder / MANIFEST
    if not path.is_file():
        raise SeedDemoError(f"{path} is missing. Run scripts/make_demo_docs.py first.")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        docs = []
        seen: set[str] = set()
        for item in raw["documents"]:
            name = str(item["file"])
            if Path(name).name != name or not (folder / name).is_file():
                raise SeedDemoError(f"{name!r} is not a file in {folder}.")
            replaces = item.get("replaces")
            if replaces is not None and replaces not in seen:
                raise SeedDemoError(f"{name}: 'replaces' must name an earlier file.")
            docs.append(
                DemoDoc(
                    name,
                    str(item["title"]),
                    dt.date.fromisoformat(item["doc_date"]),
                    replaces,
                    item.get("applies_to"),
                )
            )
            seen.add(name)
        questions = [str(q) for q in raw.get("example_questions", [])]
        try_these = [
            TryThis(str(t["question"]), str(t["answer"]), [str(s) for s in t["sources"]])
            for t in raw.get("try_these", [])
        ]
        for t in try_these:
            missing = [s for s in t.sources if s not in seen]
            if missing:
                raise SeedDemoError(f"Try these: {missing} is not a document in the manifest.")
    except (KeyError, TypeError, ValueError) as exc:
        raise SeedDemoError(f"{path} is not valid: {exc}") from None
    return Manifest(docs, questions, raw.get("profile_options"), try_these)


async def _demo_workspace(session: AsyncSession, slug: str, require_demo: bool) -> Workspace:
    ws = (
        await session.execute(select(Workspace).where(Workspace.slug == slug))
    ).scalar_one_or_none()
    if ws is None:
        raise SeedDemoError(f"Workspace '{slug}' does not exist. Run `python -m app.seed` first.")
    if require_demo and not ws.is_demo:
        raise SeedDemoError(f"Workspace '{slug}' is not a demo workspace: refusing to add files.")
    return ws


async def _publish(session: AsyncSession, doc: Document) -> None:
    published = await publishing.publish(
        session,
        workspace_id=doc.workspace_id,
        actor_user_id=None,  # the seed command, not a person (audit log shows no actor)
        document_id=doc.id,
        version_group_id=doc.version_group_id,
    )
    await session.commit()
    assert published.status == "published"  # noqa: S101


async def _ingest(
    session: AsyncSession, doc: Document, storage: Storage, embedder: Embedder, settings: Settings
) -> None:
    try:
        result = await ingest_document(
            session, document_id=doc.id, storage=storage, embedder=embedder, settings=settings
        )
    except TransientIngestError as exc:
        raise SeedDemoError(f"{exc} Start Ollama, then run this command again.") from None
    await session.refresh(doc)
    if result != "draft" or doc.status != "draft":
        raise SeedDemoError(f"{doc.original_filename}: processing failed ({doc.failure_reason}).")
    if doc.pii_findings:
        raise SeedDemoError(
            f"{doc.original_filename}: personal data was found. Demo files must have none."
        )


async def run_seed_demo(
    session: AsyncSession,
    *,
    folder: Path,
    workspace_slug: str,
    storage: Storage,
    embedder: Embedder,
    settings: Settings,
    require_demo: bool = True,
) -> list[str]:
    manifest = load_manifest(folder)
    ws = await _demo_workspace(session, workspace_slug, require_demo)
    ws.settings = {**(ws.settings or {}), "example_questions": manifest.example_questions}
    if manifest.profile_options is not None:  # 9E E1: the demo's (fictional) branch list
        ws.settings = {**ws.settings, "profile_options": manifest.profile_options}
    await session.commit()
    report = [f"Example questions set ({len(manifest.example_questions)})."]
    by_file: dict[str, Document] = {}

    for item in manifest.documents:
        data = (folder / item.file).read_bytes()
        try:
            checked = check_upload(
                data,
                item.file,
                max_bytes=settings.UPLOAD_MAX_MB * 1024 * 1024,
                max_pages=settings.UPLOAD_MAX_PAGES,
            )
        except FileRejected as exc:
            raise SeedDemoError(f"{item.file}: {exc.message}") from None
        existing = (
            await session.execute(
                select(Document).where(
                    Document.workspace_id == ws.id, Document.sha256 == checked.sha256
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            by_file[item.file] = existing
            if existing.status == "processing":
                await _ingest(session, existing, storage, embedder, settings)
            if existing.status == "draft":
                await _publish(session, existing)
                report.append(f"Published leftover draft {item.file}.")
            elif existing.status in ("published", "replaced"):
                report.append(f"{item.file}: already there ({existing.status}).")
            else:
                raise SeedDemoError(
                    f"{item.file} is in the workspace as {existing.status}. Delete it first."
                )
            continue

        base = by_file.get(item.replaces) if item.replaces else None
        if item.replaces and base is None:
            raise SeedDemoError(f"{item.file}: {item.replaces} was not loaded.")
        if base is not None:
            group = await publishing.lock_group(session, ws.id, base.version_group_id)
            group_id, version = base.version_group_id, max(d.version for d in group) + 1
        else:
            group_id, version = uuid.uuid4(), 1
        doc = Document(
            id=uuid.uuid4(),
            workspace_id=ws.id,
            version_group_id=group_id,
            version=version,
            title=item.title,
            original_filename=checked.filename,
            storage_key=storage.new_key(),
            mime_type=checked.mime_type,
            size_bytes=len(checked.data),
            sha256=checked.sha256,
            page_count=checked.page_count,
            status="processing",
            visibility="everyone",
            doc_date=item.doc_date,
            applies_to=item.applies_to or {},
        )
        storage.save(doc.storage_key, checked.data)
        session.add(doc)
        await session.commit()
        await _ingest(session, doc, storage, embedder, settings)
        await _publish(session, doc)
        by_file[item.file] = doc
        note = f" (version {version}, replaces {item.replaces})" if base is not None else ""
        report.append(f"Published {item.file}{note}.")
    report += await _seed_try_these(session, ws, manifest.try_these, by_file, embedder)
    return report


SEED_STAFF = ("demo-staff-1@demo.invalid", "demo-staff-2@demo.invalid")


async def _seed_staff(session: AsyncSession, ws: Workspace) -> list[User]:
    """Two staff accounts that can't log in (no password, inactive): the proposer and the
    approver of the Try-these answers, so the two-person rule holds for seeded answers too."""
    people = []
    for email in SEED_STAFF:
        user = await session.scalar(
            select(User).where(User.workspace_id == ws.id, User.email == email)
        )
        if user is None:
            user = User(workspace_id=ws.id, email=email, role="staff", is_active=False)
            session.add(user)
            await session.flush()
        people.append(user)
    return people


async def _seed_try_these(
    session: AsyncSession,
    ws: Workspace,
    items: list[TryThis],
    by_file: dict[str, Document],
    embedder: Embedder,
) -> list[str]:
    """9E E4: every Try-these question gets an approved verified answer, so it answers at once
    and never uses the demo's daily LLM cap. Existing ones are kept as they are."""
    if not items:
        return []
    proposer, approver = await _seed_staff(session, ws)
    report = []
    for item in items:
        exists = await session.scalar(
            select(VerifiedAnswer.id).where(
                VerifiedAnswer.workspace_id == ws.id,
                VerifiedAnswer.question == item.question,
                VerifiedAnswer.status == "approved",
            )
        )
        if exists is not None:
            continue
        [vector] = await embedder.embed([item.question])
        answer_id = uuid.uuid4()
        session.add(
            VerifiedAnswer(
                id=answer_id,
                workspace_id=ws.id,
                group_id=answer_id,
                question=item.question,
                question_embedding=vector,
                answer=item.answer,
                status="approved",
                proposed_by=proposer.id,
                approved_by=approver.id,
                approved_at=dt.datetime.now(dt.UTC),
            )
        )
        await session.flush()
        for name in item.sources:
            # the live version of the document the answer relies on
            doc = by_file[name]
            session.add(
                VerifiedAnswerSource(
                    workspace_id=ws.id, verified_answer_id=answer_id, document_id=doc.id
                )
            )
        report.append(f"Try these: {item.question}")
    await session.commit()
    return report


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Load the public demo documents.")
    parser.add_argument("--dir", default=os.environ.get("DEMO_DOCS_DIR", DEFAULT_DIR))
    parser.add_argument("--workspace", default=None, help="demo slug (default: from settings)")
    return parser.parse_args(argv)


async def _main(args: argparse.Namespace) -> list[str]:
    settings = get_settings()
    engine = make_engine(settings.DATABASE_URL)
    try:
        async with make_sessionmaker(engine)() as session:
            return await run_seed_demo(
                session,
                folder=Path(args.dir),
                workspace_slug=args.workspace or settings.DEMO_WORKSPACE_SLUG,
                storage=DiskStorage(settings.STORAGE_DIR),
                embedder=get_embedder(settings),
                settings=settings,
            )
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    try:
        for line in asyncio.run(_main(parse_args(argv))):
            print(line)
    except SeedDemoError as exc:
        print(f"Seed demo stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
