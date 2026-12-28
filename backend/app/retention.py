"""Run the retention jobs by hand (SPEC I4). Prints only counts, never personal data.

    docker compose exec api python -m app.retention --dry-run   # what would be deleted
    docker compose exec api python -m app.retention --run       # delete it now

Celery Beat runs the same jobs on its own (daily at 03:00 and hourly, Asia/Kolkata).
"""

import argparse
import asyncio

from app.core.config import get_settings
from app.core.security import utcnow
from app.database.session import make_engine, make_sessionmaker
from app.services import retention


def format_counts(title: str, counts: list[retention.Counts]) -> list[str]:
    lines = [title]
    for c in counts:
        parts = ", ".join(f"{name} {n}" for name, n in c.rows.items())
        lines.append(f"  {c.slug}: {parts}")
    return lines


async def _main(args: argparse.Namespace) -> int:
    settings = get_settings()
    dry_run = not args.run
    engine = make_engine(settings.DATABASE_URL)
    now = utcnow()
    verb = "Would delete" if dry_run else "Deleted"
    try:
        async with make_sessionmaker(engine)() as session:
            lines: list[str] = []
            if args.job in ("all", retention.DAILY):
                found = await retention.daily(session, settings, now, dry_run=dry_run)
                lines += format_counts(
                    f"{verb} (daily job: older than {settings.RETENTION_DAYS} days; "
                    f"audit log older than {settings.AUDIT_RETENTION_DAYS} days):",
                    found,
                )
            if args.job in ("all", retention.GUESTS):
                found = await retention.guests(session, settings, now, dry_run=dry_run)
                lines += format_counts(
                    f"{verb} (guest job: demo sessions ended more than "
                    f"{settings.GUEST_RETENTION_HOURS} hours ago):",
                    found,
                )
    finally:
        await engine.dispose()
    print("\n".join(lines))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="only count")
    mode.add_argument("--run", action="store_true", help="delete now")
    parser.add_argument("--job", choices=["all", retention.DAILY, retention.GUESTS], default="all")
    return asyncio.run(_main(parser.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
