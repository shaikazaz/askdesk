"""Change a workspace's display name and its branch / year / level lists (9E E1).

The same as the admin's "College settings" page, for the terminal. The slug (the /w/<slug>
link, scripts and evals use it) never changes.

    docker compose exec api python -m app.workspace_settings --slug cse \\
        --name "Student Helpdesk (pilot)" --programmes "CSE,ECE,EEE,ME,Civil" \\
        --years 4 --levels UG,PG
"""

import argparse
import asyncio
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.database.session import make_engine, make_sessionmaker
from app.models import Workspace
from app.services import audit
from app.services.documents import profiles


async def apply(
    session: AsyncSession,
    slug: str,
    *,
    name: str | None = None,
    programmes: list[str] | None = None,
    years: int | None = None,
    levels: list[str] | None = None,
) -> list[str]:
    ws = await session.scalar(select(Workspace).where(Workspace.slug == slug).with_for_update())
    if ws is None:
        raise ValueError(f"no workspace {slug!r}")
    checked = profiles.check_options(
        programmes, list(range(1, years + 1)) if years else None, levels
    )
    old = profiles.options_of(ws.settings)
    new = {
        "programmes": checked.programmes if programmes is not None else old.programmes,
        "years": checked.years if years else old.years,
        "levels": checked.levels if levels is not None else old.levels,
    }
    report = []
    if name is not None:
        if not name.strip():
            raise ValueError("name: can't be empty")
        ws.name = name.strip()[:200]
        report.append(f"Name: {ws.name}")
    ws.settings = {**(ws.settings or {}), "profile_options": new}
    branches = ", ".join(new["programmes"]) or "(none)"
    report.append(
        f"Branches: {branches}; years 1-{max(new['years'])}; levels {', '.join(new['levels'])}"
    )
    audit.record(
        session,
        workspace_id=ws.id,
        actor_user_id=None,
        action="workspace_settings_changed",
        target_type="workspace",
        target_id=ws.id,
        details={
            "fields": sorted(
                k
                for k, v in {
                    "name": name,
                    "programmes": programmes,
                    "years": years,
                    "levels": levels,
                }.items()
                if v is not None
            ),
            "by": "command line",
        },
    )
    await session.commit()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Change a workspace's name and branch lists.")
    parser.add_argument("--slug", required=True)
    parser.add_argument("--name")
    parser.add_argument("--programmes", help='comma separated, e.g. "CSE,ECE,ME"')
    parser.add_argument("--years", type=int, help="number of years, e.g. 4")
    parser.add_argument("--levels", help='"UG", "PG" or "UG,PG"')
    args = parser.parse_args(argv)

    def split(text: str | None) -> list[str] | None:
        return None if text is None else [p.strip() for p in text.split(",") if p.strip()]

    async def run() -> list[str]:
        engine = make_engine(get_settings().DATABASE_URL)
        try:
            async with make_sessionmaker(engine)() as session:
                return await apply(
                    session,
                    args.slug,
                    name=args.name,
                    programmes=split(args.programmes),
                    years=args.years,
                    levels=split(args.levels),
                )
        finally:
            await engine.dispose()

    try:
        for line in asyncio.run(run()):
            print(line)
    except ValueError as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
