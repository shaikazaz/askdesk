"""CI and security workflow rules (SPEC I3, Prompt 9B.4).

The workflows sit at the repo root (.github). CI checks out the whole repo; the dev api
container mounts only apps/api, so there these tests are skipped (reason printed).
"""

import os
import re
from pathlib import Path

import pytest
import yaml

_PARENTS = Path(__file__).resolve().parents
ROOT = Path(
    os.environ.get("ASKDESK_REPO_ROOT") or (_PARENTS[3] if len(_PARENTS) > 3 else "/no-repo")
)
WORKFLOWS = ROOT / ".github" / "workflows"

pytestmark = pytest.mark.skipif(
    not WORKFLOWS.is_dir(), reason=".github is not mounted in the dev api container (runs in CI)"
)
PINNED = re.compile(r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")


def _load(name: str) -> dict:
    data = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))  # YAML 1.1 reads the key `on` as True
    return data


def _uses(workflow: dict) -> list[str]:
    return [s["uses"] for job in workflow["jobs"].values() for s in job["steps"] if "uses" in s]


@pytest.mark.parametrize("name", ["ci.yml", "security.yml"])
def test_every_action_is_pinned_to_a_commit(name):
    uses = _uses(_load(name))
    assert uses
    loose = [u for u in uses if not PINNED.fullmatch(u)]
    assert not loose, f"pin these to a full commit SHA: {loose}"


def test_docs_only_pushes_skip_ci():
    on = _load("ci.yml")["on"]
    assert on["push"]["paths-ignore"] == ["docs/**", "**/*.md"]


def test_e2e_runs_only_when_the_app_changes():
    ci = _load("ci.yml")
    assert "needs.api.outputs.e2e == 'true'" in ci["jobs"]["e2e"]["if"]
    step = next(s for s in ci["jobs"]["api"]["steps"] if s.get("id") == "changes")
    filters = step["with"]["filters"]
    for path in ("apps/**", "docker-compose.yml", "**/package-lock.json", "**/uv.lock"):
        assert path in filters
    for path in ("demo_docs/**", ".env.example", "infra/certs/**"):  # 9C2 QA1
        assert path in filters


def test_runs_on_main_are_never_cancelled():
    # 9C2 QA1: a cancelled main run left its commits without E2E (the filter compares a push
    # only with the push before it)
    cancel = str(_load("ci.yml")["concurrency"]["cancel-in-progress"])
    assert "pull_request" in cancel and cancel != "True"


def test_security_scans_run_weekly_by_hand_and_on_code_changes():
    sec = _load("security.yml")
    assert "schedule" in sec["on"] and "workflow_dispatch" in sec["on"]
    assert "apps/**" in sec["on"]["push"]["paths"]
    assert "docs/**" not in sec["on"]["push"]["paths"]
    # The slow image scan never runs on a push.
    assert "schedule" in sec["jobs"]["images"]["if"] and "push" not in sec["jobs"]["images"]["if"]
    text = (WORKFLOWS / "security.yml").read_text(encoding="utf-8")
    for tool in ("gitleaks", "bandit", "pip-audit", "npm audit", "semgrep", "trivy"):
        assert tool in text.lower(), tool
    assert "--metrics=off" in text


def test_ignore_files_never_silence_a_whole_rule():
    for line in (ROOT / ".gitleaksignore").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            assert re.fullmatch(r"[0-9a-f]{40}:[^:]+:[\w-]+:\d+", line), line
    trivy = yaml.safe_load((ROOT / ".trivyignore.yaml").read_text(encoding="utf-8"))
    for kind in ("vulnerabilities", "misconfigurations", "secrets"):
        for entry in trivy.get(kind) or []:
            assert entry.get("paths") or entry.get("purls"), entry  # scoped, not global
            assert entry.get("statement") and entry.get("expired_at"), entry
