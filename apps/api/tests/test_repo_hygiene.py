"""9E E7: the repository is ready to be public: nothing from private/ is tracked, and the
README and the licence are there. Needs the git checkout (CI); the dev container has none."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3] if len(Path(__file__).resolve().parents) > 3 else None

pytestmark = pytest.mark.skipif(
    ROOT is None or not (ROOT / ".git").exists() or shutil.which("git") is None,
    reason="the git checkout is not mounted in the dev api container (runs in CI)",
)


def _git(*args: str) -> str:
    git = shutil.which("git") or "git"
    return subprocess.run(  # noqa: S603 - fixed arguments, no shell
        [git, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_nothing_from_private_is_tracked():
    assert _git("ls-files", "private").strip() == ""
    assert _git("ls-files", "--", "*.env", ".env").strip() == ""


def test_readme_and_licence():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for part in ("## Run it locally", "## Results", "```mermaid", "fictional", "no real users yet"):
        assert part in readme, part
    assert (ROOT / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")
