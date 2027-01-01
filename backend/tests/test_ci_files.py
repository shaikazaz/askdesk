"""CI and security workflow rules (SPEC I3, Prompt 9B.4).

The workflows sit at the repo root (.github). CI checks out the whole repo; the dev api
container mounts only backend, so there these tests are skipped (reason printed).
"""

import os
import re
from pathlib import Path

import pytest
import yaml

_PARENTS = Path(__file__).resolve().parents
ROOT = Path(os.environ.get("ASKDESK_REPO_ROOT") or _PARENTS[2])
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
    for path in (
        "backend/**",
        "frontend/**",
        "database/**",
        "docker-compose.yml",
        "**/package-lock.json",
        "**/uv.lock",
    ):
        assert path in filters
    for path in (".env.example", "infrastructure/certs/**"):  # 9C2 QA1
        assert path in filters


def test_runs_on_main_are_never_cancelled():
    # 9C2 QA1: a cancelled main run left its commits without E2E (the filter compares a push
    # only with the push before it)
    cancel = str(_load("ci.yml")["concurrency"]["cancel-in-progress"])
    assert "pull_request" in cancel and cancel != "True"


def test_security_scans_run_weekly_by_hand_and_on_code_changes():
    sec = _load("security.yml")
    assert "schedule" in sec["on"] and "workflow_dispatch" in sec["on"]
    for path in ("backend/**", "frontend/**", "database/**", "evaluation/scripts/**"):
        assert path in sec["on"]["push"]["paths"]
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


# --- 9F Part 4: it keeps working for years -------------------------------------------------


def test_ci_also_runs_every_week_with_the_browser_tests():
    ci = _load("ci.yml")
    assert "schedule" in ci["on"] and "workflow_dispatch" in ci["on"]
    e2e_if = ci["jobs"]["e2e"]["if"]
    assert "schedule" in e2e_if and "workflow_dispatch" in e2e_if


def test_a_fresh_clone_follows_the_readme_weekly():
    ci = _load("ci.yml")
    job = ci["jobs"]["fresh-clone"]
    assert "schedule" in job["if"]
    steps = " ".join(str(s.get("run", "")) for s in job["steps"])
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for command in (
        "uv run --directory backend python scripts/make_env.py",
        "docker compose up -d --build",
        "python -m app.seed --demo-only && python -m app.seed_demo",
    ):
        assert command in readme and command in steps, command
    assert "scripts/smoke_demo.py" in steps


IMAGE = re.compile(r"^\s*(?:image:|FROM)\s+(\S+)", re.M)


def test_every_image_is_pinned():
    files = [
        ROOT / "docker-compose.yml",
        ROOT / "docker-compose.prod.yml",  # Prompt 10 prep
        *ROOT.glob("*/Dockerfile"),
        *ROOT.glob("*/Dockerfile.prod"),
        *ROOT.glob("*/*.Dockerfile"),
    ]
    assert len(files) == 7, files  # two compose files, five Dockerfiles
    images = [m for f in files for m in IMAGE.findall(f.read_text(encoding="utf-8"))]
    ours = {
        "askdesk-api-dev",
        "askdesk-web-dev",
        "askdesk-playwright",
        "askdesk-api-e2e",
        "askdesk-web-e2e",
        "askdesk-api",  # production images, built on the server and tagged per version
        "askdesk-web",
    }
    for image in images:
        if image.split(":")[0] in ours:
            continue
        assert ":latest" not in image and (":" in image or "@sha256:" in image), image
        assert "@sha256:" in image or re.search(r":v?\d+\.\d+", image), (
            f"{image}: pin a digest or a full version"
        )


def test_dependabot_watches_every_kind_of_dependency():
    data = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    kinds = {u["package-ecosystem"] for u in data["updates"]}
    assert {"uv", "npm", "github-actions", "docker"} <= kinds
    assert all(u["schedule"]["interval"] == "weekly" for u in data["updates"])
    # the stack is fixed: no major upgrades as weekly PRs (Python stays 3.13)
    for update in data["updates"]:
        assert {"dependency-name": "*", "update-types": ["version-update:semver-major"]} in update[
            "ignore"
        ], update["package-ecosystem"]
    docker = next(u for u in data["updates"] if u["package-ecosystem"] == "docker")
    assert {"dependency-name": "python", "versions": [">=3.14"]} in docker["ignore"]


def test_the_image_scan_fails_only_on_findings_with_a_fix_and_images_get_security_updates():
    # 9F: the first run of the weekly image scan failed on base-image CVEs
    scan = (ROOT / ".github" / "workflows" / "security.yml").read_text(encoding="utf-8")
    assert "--ignore-unfixed" in scan and "--pkg-types os askdesk-web-dev" in scan
    for dockerfile in ("backend/Dockerfile", "frontend/Dockerfile"):
        assert "apt-get upgrade -y" in (ROOT / dockerfile).read_text(encoding="utf-8"), dockerfile
