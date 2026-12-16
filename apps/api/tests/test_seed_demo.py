"""Demo documents and the seed-demo command (SPEC A8, K1, B5)."""

import json
import os
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import AuditLog, Chunk, Document
from app.providers.fakes import FakeEmbedder
from app.seed_demo import SeedDemoError, load_manifest, main, run_seed_demo
from app.services.permissions import Viewer
from app.services.search import hybrid_search
from scripts import make_demo_docs
from tests.factories import make_workspace
from tests.fixture_builder import Para, build_pdf
from tests.search_helpers import EMBEDDER

API_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture
def demo_folder(tmp_path) -> Path:
    folder = tmp_path / "demo_docs"
    assert make_demo_docs.main(["--out", str(folder)]) == 0
    return folder


@pytest.fixture
def storage(tmp_path):
    from app.services.storage import DiskStorage

    return DiskStorage(tmp_path / "uploads")


async def seed(db_session, folder, storage, settings, slug, **kw):
    return await run_seed_demo(
        db_session,
        folder=folder,
        workspace_slug=slug,
        storage=storage,
        embedder=FakeEmbedder(dim=settings.EMBED_DIM),
        settings=settings,
        **kw,
    )


async def docs_of(db_session, ws) -> dict[str, Document]:
    rows = await db_session.execute(
        select(Document)
        .where(Document.workspace_id == ws.id)
        .execution_options(populate_existing=True)
    )
    return {d.original_filename: d for d in rows.scalars()}


async def test_seed_demo_publishes_every_file_and_replaces_v1(
    db_session, demo_folder, storage, settings
):
    ws = await make_workspace(db_session, is_demo=True)
    report = await seed(db_session, demo_folder, storage, settings, ws.slug)
    docs = await docs_of(db_session, ws)
    assert set(docs) == {f for f, *_ in make_demo_docs.DOCUMENTS}
    statuses = {name: d.status for name, d in docs.items()}
    assert statuses.pop("exam-rules-2026.pdf") == "replaced"
    assert set(statuses.values()) == {"published"}
    v1, v2 = docs["exam-rules-2026.pdf"], docs["exam-rules-2026-revised.pdf"]
    assert (v2.version_group_id, v2.version) == (v1.version_group_id, 2)
    assert all(
        d.doc_date and d.visibility == "everyone" and not d.pii_findings for d in docs.values()
    )
    chunks = await db_session.scalar(select(Chunk.id).where(Chunk.document_id == v2.id).limit(1))
    assert chunks is not None
    await db_session.refresh(ws)
    assert ws.settings["example_questions"] == make_demo_docs.EXAMPLE_QUESTIONS
    assert (
        "Published exam-rules-2026-revised.pdf (version 2, replaces exam-rules-2026.pdf)." in report
    )
    actions = (
        await db_session.execute(
            select(AuditLog.action, AuditLog.actor_user_id).where(AuditLog.workspace_id == ws.id)
        )
    ).all()
    assert sorted(a for a, _ in actions) == ["publish"] * 5 + ["replace"]
    assert {actor for _, actor in actions} == {None}  # the seed command, not a person


async def test_guests_get_the_revised_rule_never_the_replaced_one(
    db_session, demo_folder, storage, settings
):
    ws = await make_workspace(db_session, is_demo=True)
    await seed(db_session, demo_folder, storage, settings, ws.slug)
    question = "What time should I reach the examination hall before the exam starts?"
    viewer = Viewer(workspace_id=ws.id, role="member", is_guest=True)
    result = await hybrid_search(
        db_session, viewer, question, EMBEDDER.vector(question), settings=settings
    )
    titles = {h.document.title for h in result.hits}
    assert "Examination Rules 2026 (Revised)" in titles
    assert "Examination Rules 2026" not in titles  # replaced: hidden (SPEC D1)
    assert any("45 minutes" in h.chunk.content for h in result.hits)


async def test_running_twice_adds_nothing(db_session, demo_folder, storage, settings):
    ws = await make_workspace(db_session, is_demo=True)
    await seed(db_session, demo_folder, storage, settings, ws.slug)
    report = await seed(db_session, demo_folder, storage, settings, ws.slug)
    assert len(await docs_of(db_session, ws)) == 5
    assert "exam-rules-2026.pdf: already there (replaced)." in report
    assert "library-rules.pdf: already there (published)." in report


async def test_a_leftover_draft_is_published_on_the_next_run(
    db_session, demo_folder, storage, settings
):
    ws = await make_workspace(db_session, is_demo=True)
    await seed(db_session, demo_folder, storage, settings, ws.slug)
    library = (await docs_of(db_session, ws))["library-rules.pdf"]
    library.status = "draft"  # as if the first run stopped before publishing
    library.published_at = None
    await db_session.commit()
    report = await seed(db_session, demo_folder, storage, settings, ws.slug)
    assert "Published leftover draft library-rules.pdf." in report
    assert (await docs_of(db_session, ws))["library-rules.pdf"].status == "published"


async def test_refuses_a_private_workspace(db_session, demo_folder, storage, settings):
    ws = await make_workspace(db_session, is_demo=False, email_domain="college.edu")
    with pytest.raises(SeedDemoError, match="not a demo workspace"):
        await seed(db_session, demo_folder, storage, settings, ws.slug)
    assert await docs_of(db_session, ws) == {}


async def test_missing_workspace(db_session, demo_folder, storage, settings):
    with pytest.raises(SeedDemoError, match="does not exist"):
        await seed(db_session, demo_folder, storage, settings, "no-such-ws")


async def test_a_file_with_personal_data_stops_the_seed(db_session, tmp_path, storage, settings):
    folder = tmp_path / "bad"
    folder.mkdir()
    text = (
        "Students should write to office@college.example about their semester fees, hostel "
        "rooms, library cards, examination results and transport passes during this term."
    )
    (folder / "contact.pdf").write_bytes(build_pdf([[Para(text)]]))
    (folder / "demo_docs.json").write_text(
        json.dumps(
            {"documents": [{"file": "contact.pdf", "title": "Contact", "doc_date": "2026-01-01"}]}
        )
    )
    ws = await make_workspace(db_session, is_demo=True)
    with pytest.raises(SeedDemoError, match="personal data was found"):
        await seed(db_session, folder, storage, settings, ws.slug)
    assert [d.status for d in (await docs_of(db_session, ws)).values()] == ["draft"]


@pytest.mark.parametrize(
    ("documents", "message"),
    [
        ([{"file": "missing.pdf", "title": "X", "doc_date": "2026-01-01"}], "is not a file"),
        ([{"file": "../etc/passwd", "title": "X", "doc_date": "2026-01-01"}], "is not a file"),
        ([{"file": "a.pdf", "title": "X", "doc_date": "2026-13-01"}], "is not valid"),
        (
            [{"file": "a.pdf", "title": "X", "doc_date": "2026-01-01", "replaces": "b.pdf"}],
            "earlier file",
        ),
        ([{"title": "X"}], "is not valid"),
    ],
)
def test_bad_manifests_are_refused(tmp_path, documents, message):
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "demo_docs.json").write_text(json.dumps({"documents": documents}))
    with pytest.raises(SeedDemoError, match=message):
        load_manifest(tmp_path)


def test_missing_manifest_gives_a_clear_message(tmp_path, capsys):
    assert main(["--dir", str(tmp_path), "--workspace", "demo"]) == 1
    assert "demo_docs.json is missing" in capsys.readouterr().err


def test_demo_documents_are_fictional_and_have_no_personal_data():
    text = json.dumps(make_demo_docs.manifest())
    assert "@" not in text
    for name, *_rest, build in make_demo_docs.DOCUMENTS:
        pdf = build()
        assert b"fictional" in pdf, name
        assert b"@" not in pdf, name


def _committed_demo_dir() -> Path | None:
    for candidate in (os.environ.get("DEMO_DOCS_DIR"), API_DIR.parent.parent / "demo_docs"):
        if candidate and (Path(candidate) / "demo_docs.json").is_file():
            return Path(candidate)
    return None


def test_committed_demo_docs_are_exactly_the_generated_ones():
    folder = _committed_demo_dir()
    if folder is None:
        pytest.skip("demo_docs/ is not mounted here")
    assert (
        json.loads((folder / "demo_docs.json").read_text(encoding="utf-8"))
        == make_demo_docs.manifest()
    )
    for name, *_rest, build in make_demo_docs.DOCUMENTS:
        assert (folder / name).read_bytes() == build(), (
            f"{name} differs: run scripts/make_demo_docs.py"
        )
