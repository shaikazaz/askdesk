"""Dev Docker Compose rules (Prompt 9B.1, 9B.6).

The compose file sits at the repo root. CI checks out the whole repo; the dev api container
mounts only apps/api, so there these tests are skipped (reason printed).
"""

import os
from pathlib import Path

import pytest
import yaml

_PARENTS = Path(__file__).resolve().parents
COMPOSE = Path(
    os.environ.get("ASKDESK_COMPOSE_FILE")
    or (_PARENTS[3] / "docker-compose.yml" if len(_PARENTS) > 3 else "/no-compose-file")
)

pytestmark = pytest.mark.skipif(
    not COMPOSE.is_file(),
    reason="docker-compose.yml is not mounted in the dev api container (runs in CI)",
)


def _services() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]


def test_dev_api_and_worker_restart_after_a_crash() -> None:
    services = _services()
    assert services["api"]["restart"] == "unless-stopped"
    assert services["worker"]["restart"] == "unless-stopped"


def test_e2e_and_infra_services_keep_their_restart_policy() -> None:
    # Negative: only the two dev app services changed; e2e services stay one-shot.
    services = _services()
    for name in ("api-e2e", "worker-e2e", "web-e2e", "playwright"):
        assert "restart" not in services[name], name


def test_worker_reloads_only_on_app_code() -> None:
    command = _services()["worker"]["command"]
    assert command.startswith("watchfiles --filter python")
    assert command.rstrip().endswith(" app")  # /app/app only: not migrations, tests, data


def test_beat_runs_inside_the_one_dev_worker():
    # SPEC I4 (DECISIONS D34): no extra container for Celery Beat; the e2e worker has none.
    services = _services()
    assert "worker --beat --schedule /tmp/celerybeat-schedule" in services["worker"]["command"]
    assert "--concurrency=1" in services["worker"]["command"]
    assert "--beat" not in services["worker-e2e"]["command"]
    assert not any("beat" in name for name in services)


def test_the_dev_worker_waits_for_a_migrated_api() -> None:
    # 9C2 QA10: "service_started" let the worker run against the old schema
    services = _services()
    assert services["worker"]["depends_on"]["api"]["condition"] == "service_healthy"
    assert "/health" in " ".join(services["api"]["healthcheck"]["test"])


def test_redis_keeps_its_data_across_a_restart() -> None:
    """9C2 QA8: queued ingest jobs, lockouts and the daily caps live in Redis; without
    persistence a Redis restart dropped them. AOF (fsync every second) on a named volume,
    still capped at 64 MB and never evicting keys."""
    redis = _services()["redis"]
    command = redis["command"]
    assert command[command.index("--appendonly") + 1] == "yes"
    assert command[command.index("--appendfsync") + 1] == "everysec"
    assert command[command.index("--maxmemory") + 1] == "64mb"
    assert command[command.index("--maxmemory-policy") + 1] == "noeviction"
    assert "redisdata:/data" in redis["volumes"]
    assert "redisdata" in yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["volumes"]


def test_e2e_stack_raises_the_2fa_code_limit() -> None:
    """9C2 QA5: the e2e helpers log staff in many times a minute from one IP; with the
    production limit (5 codes a minute) a 429 looked like a reused code and tests flaked."""
    env = _services()["api-e2e"]["environment"]
    assert int(env["TWOFA_LIMIT_PER_MINUTE"]) >= 100


def test_real_email_is_opt_in() -> None:
    """D79: the default stack sends to Mailpit; only EMAIL_PROVIDER=brevo in .env sends real
    mail, and the browser tests can never do so, whatever .env says."""
    services = _services()
    for name in ("api", "worker"):
        env = services[name]["environment"]
        assert env["SMTP_HOST"] == "mailpit", name
        assert "EMAIL_PROVIDER" not in env, name  # .env decides; config defaults to smtp
    for name in ("api-e2e", "worker-e2e"):
        env = services[name]["environment"]
        assert (env["EMAIL_PROVIDER"], env["BREVO_API_KEY"]) == ("smtp", ""), name


def test_the_api_ends_when_its_file_watcher_dies() -> None:
    """D102: `uvicorn --reload` went on without its watcher, on old code. watchfiles is the
    main process, so its end is the end of the container, and Docker starts it again."""
    api = _services()["api"]
    assert "exec watchfiles --filter python" in api["command"]
    assert "--reload" not in api["command"]
    assert api["restart"] == "unless-stopped"
