"""Lockout recovery: reset one user's 2FA from the command line (SPEC A10).

For the owner when the phone and the backup codes are both lost (an admin can reset
another user's 2FA in the web app; nobody can reset their own there). It deletes the 2FA
secret and the backup codes, ends every session of that user and writes an audit entry
("2fa_reset", by "command line"). After it, log in with the password: staff and admins
are asked to set up 2FA again.

    docker compose exec api python -m app.reset_2fa --workspace cse --email you@example.com

Prints no secret and no code. Only someone who can run commands on the server can use it.
"""

import argparse
import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import normalize_email
from app.database.session import make_engine, make_sessionmaker
from app.models import User, Workspace
from app.services import audit
from app.services.authentication import twofactor
from app.services.authentication.sessions import TWOFA_RESET, end_all_sessions


class ResetError(Exception):
    pass


async def reset_two_factor(session: AsyncSession, workspace_slug: str, email: str) -> int:
    """Reset the user's 2FA; returns how many sessions ended. Commits."""
    workspace = await session.scalar(select(Workspace).where(Workspace.slug == workspace_slug))
    if workspace is None:
        raise ResetError(f"no workspace {workspace_slug!r}")
    user = await session.scalar(
        select(User)
        .where(
            User.workspace_id == workspace.id,
            User.email == normalize_email(email),
            User.is_guest.is_(False),
        )
        .with_for_update()
    )
    if user is None:
        raise ResetError("no such user in this workspace")
    await twofactor.turn_off(session, user)
    ended = await end_all_sessions(session, user, TWOFA_RESET)
    audit.record(
        session,
        workspace_id=workspace.id,
        actor_user_id=None,
        action="2fa_reset",
        target_type="user",
        target_id=user.id,
        details={"email": user.email, "sessions_ended": ended, "by": "command line"},
    )
    await session.commit()
    return ended


async def _main(args: argparse.Namespace) -> int:
    engine = make_engine(get_settings().DATABASE_URL)
    try:
        async with make_sessionmaker(engine)() as session:
            ended = await reset_two_factor(session, args.workspace, args.email)
    except ResetError as exc:
        print(f"Error: {exc}")
        return 1
    finally:
        await engine.dispose()
    print(
        f"2FA reset; {ended} session(s) ended. Log in with the password; staff and admins "
        "will be asked to set up 2FA again."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--email", required=True)
    return asyncio.run(_main(parser.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
