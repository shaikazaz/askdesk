"""Create the local .env from .env.example with fresh random secrets.

Usage (from apps/api):  uv run python scripts/make_env.py
The generated values are written straight into .env and never printed.
"""

import argparse
import base64
import re
import secrets
import sys
from pathlib import Path

_PARENTS = Path(__file__).resolve().parents
# apps/api/scripts/make_env.py -> parents[3] is the repo root (inside Docker there is none).
REPO_ROOT = _PARENTS[3] if len(_PARENTS) > 3 else _PARENTS[-1]
GENERATED = ("POSTGRES_PASSWORD", "JWT_SECRET", "TOTP_ENCRYPTION_KEY")
_URL_PASSWORD = re.compile(r"(://[^:/@]+:)[^@]*(@)")


def build_env(example_text: str) -> str:
    values = {
        "POSTGRES_PASSWORD": secrets.token_hex(24),  # hex: safe inside a URL
        "JWT_SECRET": secrets.token_urlsafe(48),
        # SPEC A10: a Fernet key (32 random bytes, url-safe base64) for the 2FA secrets.
        "TOTP_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    }
    out = []
    for line in example_text.splitlines():
        key = line.split("=", 1)[0].strip() if "=" in line and not line.startswith("#") else ""
        if key in values:
            line = f"{key}={values[key]}"
        elif key == "DATABASE_URL":
            # put the same password into the connection string: scheme://user:PASSWORD@host
            line = _URL_PASSWORD.sub(lambda m: m[1] + values["POSTGRES_PASSWORD"] + m[2], line)
        out.append(line)
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--example", type=Path, default=REPO_ROOT / ".env.example")
    parser.add_argument("--target", type=Path, default=REPO_ROOT / ".env")
    args = parser.parse_args(argv)

    if args.target.exists():
        print(f"{args.target} already exists. Not changing it (your database uses its password).")
        return 1
    text = build_env(args.example.read_text(encoding="utf-8"))
    args.target.write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {args.target}. New random values (hidden): {', '.join(GENERATED)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
