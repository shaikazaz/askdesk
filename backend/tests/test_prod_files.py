"""Production files (Prompt 10 prep, SPEC J1-J4): docker-compose.prod.yml, the production
Dockerfiles, the Caddyfile, the production .env example and the deploy scripts.

They sit at the repo root; CI checks out the whole repo. In the dev api container only backend
is mounted, so most of these tests are skipped there (reason printed)."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.core.config import Settings

_PARENTS = Path(__file__).resolve().parents
ROOT = Path(os.environ.get("ASKDESK_REPO_ROOT") or _PARENTS[2])
needs_repo = pytest.mark.skipif(
    not (ROOT / "docker-compose.prod.yml").is_file(),
    reason="the repo root is not mounted in the dev api container (runs in CI)",
)
API_DIR = _PARENTS[1]


def _compose() -> dict:
    return yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))


@needs_repo
def test_only_caddy_is_reachable_from_outside():
    services = _compose()["services"]
    assert services["web"]["ports"] == ["80:80", "443:443", "443:443/udp"]
    for name, service in services.items():
        if name != "web":
            assert "ports" not in service, name  # database, Redis, API: inside only


@needs_repo
def test_every_service_restarts_has_a_memory_limit_and_no_code_mounts():
    compose = _compose()
    named = set(compose["volumes"])
    for name, service in compose["services"].items():
        assert service["restart"] == "unless-stopped", name
        assert service.get("mem_limit"), name
        for volume in service.get("volumes", []):
            assert volume.split(":")[0] in named, f"{name}: {volume} (only named volumes)"


@needs_repo
def test_every_service_rotates_its_logs():
    # Review P-OPS1: without a limit the json-file logs grow until the disk is full.
    for name, service in _compose()["services"].items():
        logging = service.get("logging") or {}
        assert logging.get("driver") == "json-file", name
        assert logging.get("options", {}).get("max-size") == "10m", name
        assert logging.get("options", {}).get("max-file") == "3", name


@needs_repo
def test_the_api_trusts_exactly_caddys_fixed_address():
    compose = _compose()
    services = compose["services"]
    caddy_ip = services["web"]["networks"]["edge"]["ipv4_address"]
    for name in ("api", "worker"):
        env = services[name]["environment"]
        assert env["ENV"] == "production", name
        assert env["TRUSTED_PROXY_IPS"] == caddy_ip, name
    subnet = compose["networks"]["edge"]["ipam"]["config"][0]["subnet"]
    import ipaddress

    assert ipaddress.ip_address(caddy_ip) in ipaddress.ip_network(subnet)


@needs_repo
def test_redis_keeps_its_data_and_the_worker_runs_beat():
    services = _compose()["services"]
    assert "--appendonly" in services["redis"]["command"]
    assert "redisdata:/data" in services["redis"]["volumes"]
    assert "--beat" in services["worker"]["command"]


@needs_repo
@pytest.mark.parametrize("dockerfile", ["backend/Dockerfile.prod", "frontend/Dockerfile.prod"])
def test_production_images_run_as_a_normal_user_with_security_updates(dockerfile):
    text = (ROOT / dockerfile).read_text(encoding="utf-8")
    users = re.findall(r"^USER\s+(\S+)", text, re.M)
    assert users and users[-1] not in {"root", "0"}, dockerfile
    assert "apt-get upgrade" in text or "apk upgrade" in text, dockerfile


@needs_repo
def test_the_api_image_has_no_pip_and_no_dev_packages():
    text = (ROOT / "backend/Dockerfile.prod").read_text(encoding="utf-8")
    assert "pip uninstall -y pip" in text
    assert "uv sync --frozen --no-dev" in text
    assert "--no-proxy-headers" in text  # the app decides the visitor's IP (app/core/proxy.py)


@needs_repo
def test_the_caddyfile_matches_the_app():
    caddy = (ROOT / "infrastructure/deployment/caddy/Caddyfile").read_text(encoding="utf-8")
    assert "import /etc/caddy/caddy-headers.snippet" in caddy
    assert "import askdesk_security_headers" in caddy
    assert "handle_path /api/*" in caddy  # like the Vite proxy: /api is stripped
    assert 'Cache-Control "no-store"' in caddy  # SPEC K2: pages are never cached
    upload = int(re.search(r"max_size (\d+)MB", caddy).group(1))
    assert upload > Settings.model_fields["UPLOAD_MAX_MB"].default  # room for the form


def _production_env(replace: dict[str, str]) -> dict[str, str]:
    """infrastructure/deployment/env.production.example through make_env.py (fresh
    secrets), plus what docker-compose.prod.yml sets for the api."""
    from scripts.make_env import build_env

    text = build_env(
        (ROOT / "infrastructure/deployment/env.production.example").read_text(encoding="utf-8")
    )
    env = dict(
        line.split("=", 1)
        for line in text.splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    )
    compose_env = _compose()["services"]["api"]["environment"]
    env |= {k: str(v) for k, v in compose_env.items() if "${" not in str(v)}
    env["DATABASE_URL"] = (
        f"postgresql+asyncpg://askdesk:{env['POSTGRES_PASSWORD']}@postgres:5432/askdesk"
    )
    return env | replace


REAL_VALUES = {
    "ASKDESK_DOMAIN": "askdesk-demo.duckdns.org",
    "APP_BASE_URL": "https://askdesk-demo.duckdns.org",
    "GROQ_API_KEY": "gsk_test_only_not_a_real_key_0123456789",
    "SMTP_USER": "askdesk.demo@gmail.com",
    "SMTP_PASSWORD": "test-only-app-password",
    "EMAIL_FROM": "AskDesk Demo <askdesk.demo@gmail.com>",
}


@needs_repo
def test_the_production_example_starts_once_the_placeholders_are_replaced():
    settings = Settings(_env_file=None, **_production_env(REAL_VALUES))  # type: ignore[call-arg]
    assert settings.ENV == "production"
    assert settings.TRUSTED_PROXY_IPS == ["172.30.0.10"]
    assert settings.LLM_PROVIDERS == ["groq"]


@needs_repo
def test_the_production_example_is_refused_while_a_placeholder_is_left():
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, **_production_env({}))  # type: ignore[call-arg]
    message = str(error.value)
    for name in ("GROQ_API_KEY", "SMTP_USER or SMTP_PASSWORD", "APP_BASE_URL"):
        assert name in message, name


@needs_repo
@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
@pytest.mark.parametrize("script", ["deploy.sh", "rollback.sh", "first-run.sh"])
def test_the_deploy_scripts_are_valid_bash_and_stop_on_errors(script):
    path = ROOT / "infrastructure/deployment" / script
    # Review P-QA1: `.returncode == 0` used to sit inside the noqa comment, so the assert only
    # checked that a CompletedProcess object exists (always true) and a broken script passed.
    syntax = subprocess.run([shutil.which("bash") or "bash", "-n", str(path)], check=False)  # noqa: S603
    assert syntax.returncode == 0, f"{script} has a bash syntax error"
    text = path.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash") and "set -euo pipefail" in text
    assert "\r\n" not in text  # LF only: the server runs them


def test_celerys_redis_transport_has_its_packaging_dependency():
    # Found by the production smoke run: kombu's Redis transport imports `packaging`, which
    # it doesn't declare; dev and CI had it only through a test tool, so the production
    # worker (no dev packages) crashed at start.
    text = (API_DIR / "pyproject.toml").read_text(encoding="utf-8")
    dependencies = re.search(r"^dependencies = \[(.*?)^\]", text, re.M | re.S).group(1)
    assert re.search(r'"packaging[>=<~ ]', dependencies)
