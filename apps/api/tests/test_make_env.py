import base64
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "make_env.py"
spec = importlib.util.spec_from_file_location("make_env", SCRIPT)
make_env = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_env)

EXAMPLE = """# comment
POSTGRES_PASSWORD=changeme
DATABASE_URL=postgresql+asyncpg://askdesk:changeme@localhost:5432/askdesk
JWT_SECRET=change-me
OTHER=keep-me
"""


def read_env(path: Path) -> dict[str, str]:
    pairs = (ln.split("=", 1) for ln in path.read_text().splitlines() if "=" in ln)
    return {k: v for k, v in pairs if not k.startswith("#")}


def test_writes_random_values_without_printing_them(tmp_path, capsys):
    example, target = tmp_path / ".env.example", tmp_path / ".env"
    example.write_text(EXAMPLE)

    assert make_env.main(["--example", str(example), "--target", str(target)]) == 0

    env = read_env(target)
    out = capsys.readouterr().out
    assert env["POSTGRES_PASSWORD"] != "changeme" and len(env["POSTGRES_PASSWORD"]) == 48
    assert len(env["JWT_SECRET"]) >= 32 and env["JWT_SECRET"] != "change-me"
    assert env["DATABASE_URL"] == (
        f"postgresql+asyncpg://askdesk:{env['POSTGRES_PASSWORD']}@localhost:5432/askdesk"
    )
    assert env["OTHER"] == "keep-me"
    assert env["POSTGRES_PASSWORD"] not in out
    assert env["JWT_SECRET"] not in out
    assert "# comment" in target.read_text()


def test_two_runs_give_different_secrets(tmp_path):
    example = tmp_path / ".env.example"
    example.write_text(EXAMPLE)
    make_env.main(["--example", str(example), "--target", str(tmp_path / "a")])
    make_env.main(["--example", str(example), "--target", str(tmp_path / "b")])
    a, b = read_env(tmp_path / "a"), read_env(tmp_path / "b")
    assert a["JWT_SECRET"] != b["JWT_SECRET"]
    assert a["POSTGRES_PASSWORD"] != b["POSTGRES_PASSWORD"]


def test_refuses_to_overwrite_existing_env(tmp_path):
    example, target = tmp_path / ".env.example", tmp_path / ".env"
    example.write_text(EXAMPLE)
    target.write_text("JWT_SECRET=mine\n")
    assert make_env.main(["--example", str(example), "--target", str(target)]) == 1
    assert target.read_text() == "JWT_SECRET=mine\n"


def test_real_env_example_has_every_generated_key():
    example = make_env.REPO_ROOT / ".env.example"
    if not example.exists():
        pytest.skip("repo root not available (running inside the api container)")
    text = example.read_text(encoding="utf-8")
    for key in make_env.GENERATED:
        assert f"\n{key}=" in text


def test_generates_a_valid_2fa_encryption_key(tmp_path, capsys):
    # Found in the 9B.8 recheck: a .env made the documented way had no TOTP key.
    from app.core.config import DEV_TOTP_ENCRYPTION_KEY

    example, target = tmp_path / ".env.example", tmp_path / ".env"
    example.write_text("JWT_SECRET=change-me\nTOTP_ENCRYPTION_KEY=\n")
    assert make_env.main(["--example", str(example), "--target", str(target)]) == 0
    key = read_env(target)["TOTP_ENCRYPTION_KEY"]
    assert len(base64.urlsafe_b64decode(key)) == 32
    assert key != DEV_TOTP_ENCRYPTION_KEY
    assert key not in capsys.readouterr().out


def test_empty_totp_key_means_the_dev_key_outside_production():
    from app.core.config import DEV_TOTP_ENCRYPTION_KEY, Settings

    base = {"DATABASE_URL": "postgresql+asyncpg://u:p@db/x", "REDIS_URL": "redis://r/0"}
    dev = Settings(_env_file=None, JWT_SECRET="j" * 40, TOTP_ENCRYPTION_KEY="", **base)  # type: ignore[arg-type]
    assert dev.TOTP_ENCRYPTION_KEY.get_secret_value() == DEV_TOTP_ENCRYPTION_KEY
