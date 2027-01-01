"""9E E7: the repository is ready to be public: nothing from private/ is tracked, and the
README and the licence are there. Needs the git checkout (CI); the dev container has none."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    not (ROOT / ".git").exists() or shutil.which("git") is None,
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


# 9G: the pilot college's name, letterheads and email domain must not be in any tracked file,
# so the repo can be made public. These two files only hold the words to look FOR.
_COLLEGE = re.compile(r"\bSRM\b|srmap", re.IGNORECASE)
_ALLOWED = {
    "backend/tests/test_repo_hygiene.py",  # this check
    "backend/tests/test_demo_circulars.py",  # checks the fictional circulars don't use it
}


def test_no_real_college_name_in_tracked_files():
    found = []
    for path in _git("ls-files").splitlines():
        if path in _ALLOWED:
            continue
        try:
            text = (ROOT / path).read_text(encoding="utf-8")
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue  # binary files (PDFs, images): the demo PDFs are checked by their own test
        lock_hashes = ('"integrity"', '"resolved"')  # random base64 in package-lock.json
        for n, line in enumerate(text.splitlines(), start=1):
            if _COLLEGE.search(line) and not line.lstrip().startswith(lock_hashes):
                found.append(f"{path}:{n}")
    assert found == [], found


_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_LINK = re.compile(r"\]\(([^)]+)\)")


def test_every_number_in_the_readme_results_comes_from_the_cited_file():
    # 9G: the README said "94 questions, MRR 1.0" after the report it cited had changed
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    table = readme.split("## Results", 1)[1].split("\n\n", 2)[1]
    rows = [r for r in table.splitlines() if r.startswith("| ") and not r.startswith("| What")]
    assert rows
    for row in rows:
        _what, result, source = (c.strip() for c in row.strip("|").split("|"))
        files = _LINK.findall(source)
        assert files, f"no linked source file: {row}"
        text = " ".join((ROOT / f).read_text(encoding="utf-8") for f in files)
        found = {float(n) for n in _NUMBER.findall(text)}
        for number in _NUMBER.findall(result):
            value = float(number)
            assert value in found or any(abs(value - f) < 0.051 for f in found), (number, row)


def test_our_code_never_uses_pillow_imagemath():
    # CVE-2026-137940 is accepted in docs/SECURITY.md only because nothing uses ImageMath
    files = [f for d in ("backend/app", "backend/scripts") for f in (ROOT / d).rglob("*.py")]
    assert files
    assert [f.name for f in files if "ImageMath" in f.read_text(encoding="utf-8")] == []
