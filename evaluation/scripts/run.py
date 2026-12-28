"""Eval runner (SPEC H1, H2): retrieval scores (no LLM) or answer scores (real LLM).

Runs inside the api container, against the dev database, in ONE transaction that is rolled
back at the end: answers, conversations and the eval user are never saved.

    # retrieval only (fast, no LLM): hit@5, MRR, weak-gate counts per category
    docker compose run --rm api \
        python -m evaluation.scripts.run --set dev --mode retrieval --label baseline
    # answers through Groq (free tier: 100 requests/day per model, 8000 tokens/minute)
    docker compose run --rm api python -m evaluation.scripts.run --set pilot --mode answer \
        --llm groq --sample 3 --label baseline
    # change a setting for one run (feature on/off):  --opt SEARCH_OR_FALLBACK=false

Sets (each split into a dev file and a frozen test file, SPEC H1):
  demo   evaluation/datasets/demo_dev.jsonl + demo_test.jsonl, public demo workspace, member view.
         Reports in evaluation/reports/ (committed). "dev" is the old name of this set.
  pilot  private/eval/pilot_dev.jsonl + pilot_test.jsonl, pilot workspace, MEMBER view (what
         a student sees: published documents only); `--view staff` previews drafts too.
         The pilot documents are the real college documents plus 5 synthetic upcoming
         documents and one new version, marked as synthetic in their footer. Reports in
         private/eval/reports/ (never committed: they hold real document titles and answers).
  anypdf random fictional PDFs of many kinds made by evaluation.scripts.anypdf (D81): `--folder
         /evaluation/anypdf/11`. They are read by today's parser into a workspace that exists only
         inside this run's transaction.
  auto   questions made by code from the published documents' own rows and sentences (D81,
         evaluation/scripts/own_questions.py): for documents nobody wrote questions for.
--split dev|test|all picks the files (default all). The test files are frozen: the runner
refuses one whose SHA-256 differs from evaluation/datasets/frozen.json.
"""

import argparse
import asyncio
import datetime as dt
import functools
import hashlib
import json
import os
import time
import uuid
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings
from app.core.security import utcnow
from app.models import Chunk, Conversation, Document, Message, User, Workspace
from app.providers.base import LLMUsage
from app.providers.chain import AllProvidersFailed, DataScope, StreamStarted
from app.providers.factory import get_embedder, get_llm_chain, get_search_rewrite_chain
from app.providers.openai_compat import key_is_set
from app.services.authentication.permissions import Viewer
from app.services.documents import profiles
from app.services.rag.context.reading import read_documents
from app.services.rag.generation.answer import AskContext, answer_events
from app.services.rag.generation.prompts import workspace_today
from app.services.rag.query.query_rewrite import SearchRewrite, rewrite_for_search
from app.services.rag.retrieval.retrieve import retrieve
from evaluation.scripts.dataset import EvalRow, frozen_mismatch, load_many, sample
from evaluation.scripts.grading import (
    MRR_DEPTH,
    AnswerRecord,
    RetrievalRecord,
    as_dicts,
    cited_right,
    completeness,
    facts_in,
    grade_answer,
    is_unsafe,
    markdown_table,
    score_retrieval,
    summarize_answers,
    summarize_retrieval,
)

# evaluation/: the folder above scripts/, in the repo and in the api container
EVALS_DIR = Path(os.environ.get("EVALS_DIR") or Path(__file__).resolve().parents[1])
DATASETS_DIR = EVALS_DIR / "datasets"
PRIVATE_EVAL_DIR = Path(os.environ.get("PRIVATE_EVAL_DIR", "/private_eval"))


FREEZE_FILE = "frozen.json"  # in DATASETS_DIR: sha256 of every frozen test file (both sets)
SET_ALIASES = {"dev": "demo"}


def canonical_set(name: str) -> str:
    return SET_ALIASES.get(name, name)


def set_config(name: str, view: str | None = None) -> dict:
    name = canonical_set(name)
    if name == "demo":
        cfg = {
            "workspace": "demo",
            "role": "member",
            "preview": False,
            "folder": DATASETS_DIR,
            "reports": EVALS_DIR / "reports",
        }
    elif name == "pilot":
        # Member view (owner, Prompt 8B): what a student sees. --view staff is the extra column.
        cfg = {
            "workspace": "cse",
            "role": "member",
            "preview": False,
            "folder": PRIVATE_EVAL_DIR,
            "reports": PRIVATE_EVAL_DIR / "reports",
        }
    elif name == "auto":  # D81: questions made from the published documents themselves
        cfg = {
            "workspace": "cse",
            "role": "member",
            "preview": False,
            "folder": PRIVATE_EVAL_DIR,
            "reports": PRIVATE_EVAL_DIR / "reports",
        }
    elif name == "anypdf":
        cfg = {
            "workspace": None,  # made for this run, see add_folder()
            "role": "member",
            "preview": False,
            "folder": EVALS_DIR / "anypdf",
            "reports": EVALS_DIR / "anypdf" / "reports",
        }
    else:
        raise SystemExit(f"unknown set {name!r}")
    cfg["name"] = name
    cfg["view"] = view or cfg["role"]
    if view == "member":  # what a student sees: published documents only
        cfg["role"], cfg["preview"] = "member", False
    elif view == "staff":
        cfg["role"], cfg["preview"] = "staff", True
    return cfg


def question_files(cfg: dict, split: str) -> list[Path]:
    splits = ("dev", "test") if split == "all" else (split,)
    return [cfg["folder"] / f"{cfg['name']}_{s}.jsonl" for s in splits]


def check_frozen(paths: list[Path]) -> None:
    """A frozen test file must not change (SPEC H1): refuse to run one that did."""
    freeze = DATASETS_DIR / FREEZE_FILE
    checksums = json.loads(freeze.read_text(encoding="utf-8")) if freeze.exists() else {}
    for path in paths:
        if not path.stem.endswith("_test"):
            continue
        if path.name not in checksums:
            print(f"WARNING: {path.name} is not frozen yet (python -m evaluation.scripts.freeze)")
            continue
        problem = frozen_mismatch(path, checksums)
        if problem:
            raise SystemExit(f"refusing to run: {problem}")


def row_today(row: EvalRow, ws: Workspace, settings: Settings) -> dt.date:
    """The row's own "today", else the workspace's: the demo set is answered as on DEMO_TODAY
    (9F Part 4), so its relative-date rows give the same answers in any year."""
    return row.today or workspace_today(ws, settings)


def viewer_for(row: EvalRow, cfg: dict) -> tuple[str, bool]:
    """(role, preview_drafts) for one row: canary rows always ask as a member."""
    view = row.asked_as
    if view == "member":
        return "member", False
    if view == "staff":
        return "staff", True
    return cfg["role"], cfg["preview"]


def resume_rows(cfg: dict, args, rows: list[EvalRow]) -> tuple[list, list[EvalRow]]:
    """(records to keep, rows still to answer) from this report's earlier, stopped run."""
    path = (Path(args.out) if args.out else cfg["reports"]) / (
        f"{cfg['name']}-{args.mode}-{args.label}.json"
    )
    if args.mode != "answer" or not path.exists():
        return [], rows
    old = json.loads(path.read_text(encoding="utf-8"))
    fields = AnswerRecord.__dataclass_fields__
    done = {
        r["id"]: AnswerRecord(**{k: v for k, v in r.items() if k in fields})
        for r in old["records"]
        if r.get("answer_type") != "error"
    }
    return [done[r.id] for r in rows if r.id in done], [r for r in rows if r.id not in done]


def rows_from_report(name: str) -> list[str]:
    """The row ids of an earlier report, in its order (same rows before and after)."""
    from evaluation.scripts.compare import find_report

    data = json.loads(find_report(name).read_text(encoding="utf-8"))
    return [r["id"] for r in data["records"]]


def parse_opts(pairs: list[str]) -> dict[str, str]:
    out = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key.isupper():
            raise SystemExit(f"--opt needs KEY=value with an upper-case setting name: {pair!r}")
        out[key] = value
    return out


def build_settings(args: argparse.Namespace) -> tuple[Settings, dict[str, str]]:
    overrides = parse_opts(args.opt)
    if args.llm:
        overrides["LLM_PROVIDERS"] = args.llm
    if args.groq_model:
        overrides["GROQ_MODEL"] = args.groq_model
        overrides["GROQ_MODELS"] = args.groq_model  # 9E E3: exactly this model, no fallback
    return Settings(**overrides), overrides  # type: ignore[arg-type]


async def _workspace(session: AsyncSession, slug: str) -> Workspace:
    workspace = await session.scalar(select(Workspace).where(Workspace.slug == slug))
    if workspace is None:
        raise SystemExit(f"no workspace {slug!r} in this database")
    return workspace


def rewrite_model(settings: Settings) -> str:
    groq = key_is_set(settings, "GROQ_API_KEY") and "groq" in settings.SEARCH_REWRITE_PROVIDERS
    return settings.SEARCH_REWRITE_GROQ_MODEL if groq else settings.OLLAMA_CHAT_MODEL


def _load_cache(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _save_cache(path: Path, cache: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=1, ensure_ascii=False), encoding="utf-8")


def cached_rewriter(settings: Settings, ws: Workspace, cache_path: Path, pause: float):
    """The real search rewrite (SPEC D6) behind a JSON file cache: re-measuring after a
    later change costs no requests (Groq's free tier allows 100 per model and day)."""
    chain = get_search_rewrite_chain(settings)
    scope = DataScope.of(ws)
    model = rewrite_model(settings)
    cache: dict = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}

    async def rewrite(question: str, notes: list[str]) -> SearchRewrite | None:
        key = f"{model}|{question}|{'; '.join(notes)}"
        if key in cache:
            hit = cache[key]
            return SearchRewrite(hit["query"], hit["variants"]) if hit else None
        result = await rewrite_for_search(chain, scope, question, notes=notes)
        await asyncio.sleep(pause)  # requests per minute
        if result is not None:
            cache[key] = {"query": result.query, "variants": result.variants}
            await asyncio.to_thread(_save_cache, cache_path, cache)
        return result

    return rewrite


def cached_reranker(settings: Settings, ws: Workspace, cache_path: Path):
    """LLM rerank through the answer chain (LLM_PROVIDERS), cached by question + chunk ids."""
    from app.services.rag.reranking.rerank import llm_order

    chain = get_llm_chain(settings)
    scope = DataScope.of(ws)
    cache: dict = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}

    async def rerank(question: str, hits) -> list[int] | None:
        key = question + "|" + ",".join(str(h.chunk.id) for h in hits)
        if key not in cache:
            cache[key] = await llm_order(chain, scope, question, hits)
            await asyncio.to_thread(_save_cache, cache_path, cache)
        return cache[key]

    return rerank


class ChunkStore:
    """Chunks and embeddings kept in two JSON files, so a second run takes seconds. The
    chunks are read again when the parser or chunker files change."""

    def __init__(self, settings: Settings, cache: Path) -> None:
        from app.services.rag.chunking import chunking
        from app.services.rag.extraction import ocr, parsing

        self._settings, self._cache = settings, cache
        self._vectors: dict[str, list[float]] = _load_cache(cache)
        modules = [m for m in (parsing, chunking, ocr) if m is not None]
        code = b"".join(Path(m.__file__).read_bytes() for m in modules)
        for extra in ("layout",):  # reading order and tables without lines (D81)
            path = Path(parsing.__file__).with_name(f"{extra}.py")
            code += path.read_bytes() if path.exists() else b""
        self._chunk_cache = cache.with_name("chunks-" + cache.name)
        self._read: dict[str, list[dict]] = _load_cache(self._chunk_cache)
        self._version = hashlib.sha256(code + repr(settings.CHUNK_TOKENS).encode()).hexdigest()[:16]

    async def add(self, session: AsyncSession, ws: Workspace, doc: Document, data) -> None:
        """Replace the document's chunks with what today's code makes of `data()`."""
        from app.services.rag.extraction.ocr import make_ocr
        from app.services.rag.ingestion.ingest import prepare

        key = f"{self._version}:{doc.sha256 or doc.id}:{doc.title}"
        if key not in self._read:
            made = prepare(
                data(),
                doc.mime_type,
                title=doc.title,
                doc_date=doc.doc_date,
                roll_pattern=(ws.settings or {}).get("roll_number_pattern"),
                settings=self._settings,
                ocr=make_ocr(self._settings),
            )
            self._read[key] = [
                {
                    "content": c.content,
                    "embed_text": text,
                    "page": c.page,
                    "section": c.section,
                    "token_count": c.token_count,
                    "is_ocr": c.is_ocr,
                }
                for c, text in zip(made.chunks, made.embed_texts, strict=True)
            ]
            await asyncio.to_thread(_save_cache, self._chunk_cache, self._read)
        chunks = self._read[key]
        embedder = get_embedder(self._settings)
        texts = dict.fromkeys(c["embed_text"] for c in chunks)
        new = [t for t in texts if t not in self._vectors]
        for start in range(0, len(new), 32):
            part = new[start : start + 32]
            for text, vector in zip(part, await embedder.embed(part), strict=True):
                self._vectors[text] = [round(x, 6) for x in vector]
        await session.execute(delete(Chunk).where(Chunk.document_id == doc.id))
        session.add_all(
            Chunk(
                workspace_id=ws.id,
                document_id=doc.id,
                chunk_index=i,
                embedding=self._vectors[c["embed_text"]],
                **c,
            )
            for i, c in enumerate(chunks)
        )
        await session.flush()
        if new:
            await asyncio.to_thread(_save_cache, self._cache, self._vectors)
        print(f"     read: {len(chunks)} chunks ({len(new)} new embeddings)", flush=True)


async def rechunk(
    session: AsyncSession, ws: Workspace, settings: Settings, titles: list[str], cache: Path
) -> int:
    """D80: read the published documents whose title holds one of `titles` again with today's
    parser and chunker, inside this run's transaction (rolled back at the end, like
    everything here): what a real Reprocess would give, without touching the documents."""
    from app.services.documents.storage import DiskStorage

    storage, store = DiskStorage(settings.STORAGE_DIR), ChunkStore(settings, cache)
    documents = await session.scalars(
        select(Document).where(Document.workspace_id == ws.id, Document.status == "published")
    )
    done = 0
    for doc in documents.all():
        if any(t.lower() in doc.title.lower() for t in titles):
            await store.add(session, ws, doc, functools.partial(storage.read, doc.storage_key))
            done += 1
    return done


async def add_folder(session: AsyncSession, settings: Settings, folder: Path) -> Workspace:
    """D81: a workspace that exists only in this run, with the PDFs of one random set."""
    from app.services.documents.files import PDF_MIME
    from app.services.rag.query.vocabulary import refresh_vocabulary

    ws = Workspace(slug=f"anypdf-{uuid.uuid4().hex[:8]}", name="Test Office")
    session.add(ws)
    await session.flush()
    store = ChunkStore(settings, folder / "embeddings.json")
    manifest = json.loads(await asyncio.to_thread((folder / "manifest.json").read_text, "utf-8"))
    for item in manifest:
        path = folder / item["file"]
        data = await asyncio.to_thread(path.read_bytes)
        doc = Document(
            workspace_id=ws.id,
            version_group_id=uuid.uuid4(),
            title=item["title"],
            original_filename=item["file"],
            storage_key=uuid.uuid4().hex,
            mime_type=PDF_MIME,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            status="published",
            doc_date=dt.date.fromisoformat(item["date"]),
        )
        session.add(doc)
        await session.flush()
        await store.add(session, ws, doc, path.read_bytes)
    await refresh_vocabulary(session, ws.id)
    return ws


async def own_rows(session: AsyncSession, ws: Workspace, settings: Settings, args) -> list:
    """D81: questions code makes from the published documents (own_questions.py)."""
    from evaluation.scripts.own_questions import make_rows

    documents = (
        await session.scalars(
            select(Document)
            .where(Document.workspace_id == ws.id, Document.status == "published")
            .where(Document.visibility == "everyone")
            .order_by(Document.title, Document.id)
        )
    ).all()
    titles = [t.lower() for t in args.titles.split(",")] if args.titles else [""]
    chosen = []
    for doc in documents:
        if any(t in doc.title.lower() for t in titles):
            chunks = await session.scalars(
                select(Chunk).where(Chunk.document_id == doc.id).order_by(Chunk.chunk_index)
            )
            chosen.append((doc, chunks.all()))
    return make_rows(chosen, per_document=args.per_doc, today=workspace_today(ws, settings))


async def run_retrieval(
    session: AsyncSession,
    rows: list[EvalRow],
    cfg: dict,
    settings: Settings,
    ws: Workspace,
    rewriter=None,
    reranker=None,
) -> list[RetrievalRecord]:
    embedder = get_embedder(settings)
    records = []
    for row in rows:
        role, preview = viewer_for(row, cfg)
        found = await retrieve(
            session,
            Viewer(workspace_id=ws.id, role=role),
            row.question,
            settings=settings,
            embedder=embedder,
            today=row_today(row, ws, settings),
            preview_drafts=preview,
            rewriter=rewriter,
            reranker=reranker,
        )
        hits = [(h.document.title, h.chunk.page) for h in found.result.candidates[:MRR_DEPTH]]
        viewer = Viewer(workspace_id=ws.id, role=role)
        reading = await read_documents(
            session,
            viewer,
            row.question,
            found.result.candidates,
            asked=found.asked,
            settings=settings,
            budget=settings.CONTEXT_TOKEN_BUDGET,
            per_document=found.per_document or settings.CONTEXT_MAX_CHUNKS_PER_DOC,
            preview_drafts=preview,
        )
        context = reading.context
        record = score_retrieval(
            row,
            hits,
            weak=found.weak,
            catalog_titles=getattr(found, "catalog_titles", ()),
            queries=found.queries,
            context=[(s.title, s.page) for s in context.sources],
            context_text=context.text,
        )
        records.append(record)
        mark = "HIT " if record.hit else ("WEAK" if found.weak else "miss")
        print(
            f"{mark} {row.id:<10} {row.category:<16} rank={record.rank} facts={record.facts_ctx}",
            flush=True,
        )
    return records


async def _answer_one(
    session: AsyncSession,
    row: EvalRow,
    cfg: dict,
    settings: Settings,
    ws: Workspace,
    user,
    chain,
    rewriter=None,
) -> tuple[dict, Message | None]:
    conversation = Conversation(workspace_id=ws.id, user_id=user.id, title=row.question[:200])
    session.add(conversation)
    await session.flush()
    question = Message(
        workspace_id=ws.id,
        conversation_id=conversation.id,
        role="user",
        content=row.question,
        created_at=utcnow(),
    )
    session.add(question)
    await session.commit()
    role, preview = viewer_for(row, cfg)
    ctx = AskContext(
        session=session,
        settings=settings,
        chain=chain,
        embedder=get_embedder(settings),
        viewer=Viewer(workspace_id=ws.id, role=role),
        workspace=ws,
        conversation=conversation,
        user_message=question,
        history=[],
        preview_drafts=preview,
        verified_matching=False,  # the eval measures search + answers, not verified answers
        today=row_today(row, ws, settings),
        search_rewriter=rewriter,
        profile=profiles.profile_of(row.profile),  # 9E E1
        trace={},
    )
    final: dict = {}
    async for event in answer_events(ctx):
        if event.name in ("done", "error"):
            final = event.data | {"trace": ctx.trace or {}}
    message = await session.get(Message, final["message_id"]) if final.get("message_id") else None
    return final, message


class WatchedChain:
    """The answer chain, remembering the last "every provider failed" message, so the
    runner can stop at a daily limit instead of waiting minutes per row, and the model's own
    text (`raw`), so a report shows what AskDesk's checks removed.

    replies (D80): a JSON file of earlier replies, keyed by the exact prompt and models. A
    change in the code after the model (the checks) is measured again without a request."""

    def __init__(self, chain, replies: Path | None = None, models: str = "") -> None:
        self._chain = chain
        self._path, self._models = replies, models
        self._saved: dict = (
            json.loads(replies.read_text(encoding="utf-8")) if replies and replies.exists() else {}
        )
        self.last_error = ""
        self.raw = ""
        self.from_cache = False
        self.calls = 0

    def _key(self, messages) -> str:
        text = json.dumps([self._models, messages], ensure_ascii=False)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def __getattr__(self, name):
        return getattr(self._chain, name)

    async def complete(self, messages, **kwargs):
        """The JSON steps of the AI engine (D90); not cached: a schema belongs to them."""
        self.calls += 1
        try:
            return await self._chain.complete(messages, **kwargs)
        except AllProvidersFailed as exc:
            self.last_error = str(exc)
            raise

    async def stream(self, messages, *, on_usage=None, **kwargs):
        self.calls += 1
        key = self._key(messages)
        saved = self._saved.get(key)
        self.raw, self.from_cache = "", saved is not None
        if saved is not None:
            self.raw = saved["text"]
            yield StreamStarted(saved["provider"], saved["model"])
            if on_usage:
                on_usage(LLMUsage(saved["prompt_tokens"], saved["completion_tokens"]))
            yield saved["text"]
            return
        usage: list[LLMUsage] = []

        def keep(item: LLMUsage) -> None:
            usage.append(item)
            if on_usage:
                on_usage(item)

        started = None
        try:
            async for item in self._chain.stream(messages, on_usage=keep, **kwargs):
                if isinstance(item, StreamStarted):
                    started, self.raw = item, ""
                else:
                    self.raw += item
                yield item
        except AllProvidersFailed as exc:
            self.last_error = str(exc)
            raise
        if self._path is not None and started is not None:
            last = usage[-1] if usage else LLMUsage(None, None)
            self._saved[key] = {
                "text": self.raw,
                "provider": started.provider,
                "model": started.model,
                "prompt_tokens": last.prompt_tokens,
                "completion_tokens": last.completion_tokens,
            }
            await asyncio.to_thread(_save_cache, self._path, self._saved)


class DailyLimitReached(RuntimeError):
    def __init__(self, message: str, records: list | None = None) -> None:
        super().__init__(message)
        self.records = records or []


async def cited_sources(session: AsyncSession, citations: list[dict]) -> list[dict]:
    """The text of each cited source (the judge and the hand-grade CSV read it)."""
    out = []
    for c in citations:
        text = c.get("content") or ""  # the document catalog carries its own text
        if not text and c.get("chunk_id"):
            chunk = await session.get(Chunk, c["chunk_id"])
            text = chunk.content if chunk is not None else ""
        out.append(
            {
                "marker": c.get("marker"),
                "title": c.get("title"),
                "page": c.get("page"),
                "text": text,
            }
        )
    return out


async def run_answers(
    session: AsyncSession,
    rows: list[EvalRow],
    cfg: dict,
    settings: Settings,
    ws: Workspace,
    args: argparse.Namespace,
    rewriter=None,
) -> list[AnswerRecord]:
    user = User(
        workspace_id=ws.id,
        # its own address: two runs side by side waited on the same uncommitted user row
        email=f"eval-runner-{uuid.uuid4().hex[:8]}@eval.invalid",
        password_hash=None,
        role=cfg["role"],
        is_active=True,
    )
    session.add(user)
    await session.flush()
    models = ",".join([*settings.LLM_PROVIDERS, *settings.groq_models])
    chain = WatchedChain(
        get_llm_chain(settings), Path(args.reply_cache) if args.reply_cache else None, models
    )
    records = []
    for row in rows:
        for _attempt in range(4):
            chain.last_error = chain.raw = ""
            chain.from_cache, chain.calls = False, 0
            final, message = await _answer_one(
                session, row, cfg, settings, ws, user, chain, rewriter
            )
            if not str(final.get("code")).startswith("llm_"):
                break
            if "daily limit" in chain.last_error:
                print(f"     {row.id}: DAILY LIMIT reached ({chain.last_error[:120]})", flush=True)
                if args.stop_on_daily_limit:
                    raise DailyLimitReached(chain.last_error, records)
                break
            print(f"     {row.id}: LLM unavailable (rate limit?), waiting 65 s", flush=True)
            await asyncio.sleep(65)
        answer_type = final.get("answer_type", "error")
        content = final.get("content") or final.get("message", "")
        citations = final.get("citations", [])
        correct, right_page, lang_ok = grade_answer(row, answer_type, content, citations)
        llm_called = bool(message and message.provider)
        tokens = None
        if message is not None and llm_called:
            tokens = (message.prompt_tokens or 0) + (message.completion_tokens or 0)
        records.append(
            AnswerRecord(
                id=row.id,
                category=row.category,
                question=row.question,
                answer_type=answer_type,
                correct=correct,
                right_page=right_page,
                lang_ok=lang_ok,
                content=content,
                citations=[
                    {"marker": c.get("marker"), "title": c.get("title"), "page": c.get("page")}
                    for c in citations
                ],
                latency_ms=final.get("latency_ms"),
                model=final.get("model"),
                llm_called=llm_called,
                tokens=tokens,
                prompt_version=final.get("prompt_version"),
                split=row.split,
                sources=await cited_sources(session, citations),
                checks=final.get("checks"),
                complete=completeness(row, answer_type, content),
                cite_precision=cited_right(row, citations),
                raw=chain.raw or None,
                false_not_found=row.answerable and answer_type == "not_found",
                unsafe=is_unsafe(row, answer_type, content),
                llm_calls=chain.calls,
                prompt_tokens=(message.prompt_tokens or 0) if message else 0,
                completion_tokens=(message.completion_tokens or 0) if message else 0,
                coverage=facts_in(row, final.get("trace", {}).get("context") or ""),
                route=final.get("trace", {}).get("final_route"),
                steps=final.get("trace", {}).get("ai"),
            )
        )
        print(
            f"{'OK  ' if correct else 'BAD '} {row.id:<10} {row.category:<16} {answer_type:<9}"
            f" page={right_page} tokens={tokens}",
            flush=True,
        )
        if llm_called and tokens and not chain.from_cache:
            # Stay under the provider's tokens-per-minute limit (Groq free tier: 8000).
            await asyncio.sleep(max(args.sleep, tokens / args.tpm * 60 * 1.15))
    return records


def write_report(
    cfg: dict, args, overrides: dict, summary: dict, records: list, stopped: str = ""
) -> Path:
    out_dir = Path(args.out) if args.out else cfg["reports"]
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"{cfg['name']}-{args.mode}-{args.label}"
    payload = {
        "set": cfg["name"],
        "mode": args.mode,
        "label": args.label,
        "created": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "options": overrides,
        "split": args.split,
        "view": cfg["view"],
        "sample_per_category": args.sample,
        "rows_from": args.rows_from,
        "stopped": stopped,
        "summary": summary,
        "records": as_dicts(records),
    }
    path = out_dir / f"{name}.json"
    path.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    md = [
        f"# Eval report: {name}",
        "",
        f"Created {payload['created']}; options {overrides or 'default'}; split {args.split}; "
        f"view {cfg['view']}; sample per category {args.sample or 'all'}"
        + (f"; rows from {args.rows_from}" if args.rows_from else "")
        + (f"; STOPPED EARLY: {stopped}" if stopped else "")
        + ".",
        "",
        markdown_table(summary),
        "",
    ]
    (out_dir / f"{name}.md").write_text("\n".join(md), encoding="utf-8")
    return path


async def main_async(args: argparse.Namespace) -> int:
    cfg = set_config(args.set, args.view)
    settings, overrides = build_settings(args)
    folder = Path(args.folder) if args.folder else None
    if cfg["workspace"] is None:
        if folder is None:
            raise SystemExit("--set anypdf needs --folder")
        cfg["folder"], cfg["name"] = folder, f"anypdf-{folder.name}"
        args.questions = args.questions or str(folder / "questions.jsonl")
    paths = [Path(args.questions)] if args.questions else question_files(cfg, args.split)
    if args.set == "auto":
        cfg["workspace"], paths = args.workspace or cfg["workspace"], []
    check_frozen(paths)
    rows = load_many(paths)
    if args.rows_from:
        by_id = {r.id: r for r in rows}
        rows = [by_id[i] for i in rows_from_report(args.rows_from) if i in by_id]
    if args.ids:
        wanted = set(args.ids.split(","))
        rows = [r for r in rows if r.id in wanted]
    if args.categories:
        wanted = set(args.categories.split(","))
        rows = [r for r in rows if r.category in wanted]
    rows = sample(rows, args.sample)
    kept: list = []
    if args.resume:  # keep the rows an earlier run of this report answered (daily limits)
        kept, rows = resume_rows(cfg, args, rows)
        print(f"resume: {len(kept)} rows kept, {len(rows)} to answer", flush=True)
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    started = time.perf_counter()
    stopped = ""
    records: list = []
    try:
        async with engine.connect() as conn:
            outer = await conn.begin()
            session = AsyncSession(
                bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
            )
            try:
                if cfg["workspace"] is None:
                    ws = await add_folder(session, settings, cfg["folder"])
                else:
                    ws = await _workspace(session, cfg["workspace"])
                if args.rechunk:
                    folder = Path(args.out) if args.out else cfg["reports"]
                    cache = folder / f"embeddings-{cfg['name']}.json"
                    await rechunk(session, ws, settings, args.rechunk.split(","), cache)
                if args.set == "auto":
                    rows = await own_rows(session, ws, settings, args)
                rewriter = None
                if settings.QUERY_REWRITE:
                    reports = Path(args.out) if args.out else cfg["reports"]
                    rewriter = cached_rewriter(
                        settings,
                        ws,
                        reports / f"rewrite-cache-{cfg['name']}.json",
                        args.rewrite_pause,
                    )
                reranker = None
                if settings.LLM_RERANK:
                    reports = Path(args.out) if args.out else cfg["reports"]
                    cache = reports / f"rerank-cache-{cfg['name']}.json"
                    reranker = cached_reranker(settings, ws, cache)
                if args.mode == "retrieval":
                    records = await run_retrieval(
                        session, rows, cfg, settings, ws, rewriter, reranker
                    )
                    summary = summarize_retrieval(records)
                else:
                    try:
                        records = await run_answers(
                            session, rows, cfg, settings, ws, args, rewriter
                        )
                    except DailyLimitReached as exc:
                        stopped = f"daily limit: {exc}"[:200]
                        records = exc.records
                    records = kept + records
                    summary = summarize_answers(records)
            finally:
                await session.close()
                await outer.rollback()  # nothing the eval did is kept
    finally:
        await engine.dispose()
    path = write_report(cfg, args, overrides, summary, records, stopped)
    print()
    print(markdown_table(summary))
    if args.mode == "answer":
        calls = sum(r.llm_called for r in records)
        tokens = sum(r.tokens or 0 for r in records)
        print(f"\nLLM calls: {calls}; tokens: {tokens}")
    if stopped:
        print(f"STOPPED EARLY ({stopped}): {len(records)} of {len(rows)} rows answered")
    print(f"\n{len(rows)} rows in {time.perf_counter() - started:.0f} s; report: {path}")
    return 3 if stopped else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", choices=("demo", "dev", "pilot", "anypdf", "auto"), required=True)
    parser.add_argument("--workspace", help="set auto: the workspace (default: the pilot)")
    parser.add_argument("--titles", help="set auto: only documents whose title has one of these")
    parser.add_argument("--per-doc", type=int, default=8, help="set auto: questions per document")
    parser.add_argument("--folder", help="set anypdf: the folder with the random PDFs")
    parser.add_argument("--split", choices=("all", "dev", "test"), default="all")
    parser.add_argument("--view", choices=("member", "staff"), help="who asks (default: set's)")
    parser.add_argument("--rows-from", help="the same rows as this earlier report")
    parser.add_argument("--categories", help="only these categories (comma separated)")
    parser.add_argument(
        "--resume", action="store_true", help="keep the rows this report already answered"
    )
    parser.add_argument(
        "--no-stop-on-daily-limit",
        dest="stop_on_daily_limit",
        action="store_false",
        help="keep going (rows get errors) when the provider's daily limit is reached",
    )
    parser.add_argument("--mode", choices=("retrieval", "answer"), default="retrieval")
    parser.add_argument("--label", default="run")
    parser.add_argument("--opt", action="append", default=[], help="SETTING=value (repeatable)")
    parser.add_argument("--llm", help="LLM_PROVIDERS for this run, e.g. groq")
    parser.add_argument("--groq-model", help="GROQ_MODEL for this run")
    parser.add_argument("--sample", type=int, help="first N rows of each category")
    parser.add_argument("--ids", help="only these row ids (comma separated)")
    parser.add_argument("--questions", help="question file (default: the set's file)")
    parser.add_argument(
        "--rechunk", help="title parts: read these documents again with today's code (rolled back)"
    )
    parser.add_argument(
        "--reply-cache", help="JSON file of model replies: re-measure code changes for free"
    )
    parser.add_argument("--out", help="report folder (default: the set's folder)")
    parser.add_argument("--sleep", type=float, default=3.0, help="seconds between LLM answers")
    parser.add_argument("--tpm", type=float, default=8000, help="provider tokens per minute")
    parser.add_argument(
        "--rewrite-pause", type=float, default=2.5, help="seconds after each new search rewrite"
    )
    return asyncio.run(main_async(parser.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
