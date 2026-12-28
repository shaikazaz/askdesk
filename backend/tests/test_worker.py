from app.core.config import Settings
from app.worker import celery_app, make_celery, ping


def test_ping_task_runs():
    assert ping.apply().get() == "pong"


def test_ping_task_is_registered_by_name():
    assert "system.ping" in celery_app.tasks


def test_worker_uses_redis_from_settings_and_json_only():
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        DATABASE_URL="postgresql+asyncpg://u:p@db/x",
        REDIS_URL="redis://broker-host:6379/3",
        JWT_SECRET="w" * 40,
    )
    app = make_celery(settings)
    assert app.conf.broker_url == "redis://broker-host:6379/3"
    assert app.conf.accept_content == ["json"]  # pickle is refused
    assert app.conf.task_acks_late is True
    assert app.conf.worker_prefetch_multiplier == 1
