"""9C2 QA4: the CI-only skip rule itself (pytester runs a tiny suite with CI=true)."""

from pathlib import Path

RULE = (
    "import os\nimport pytest\n# 9C2 QA4:"
    + (Path(__file__).parent / "conftest.py").read_text(encoding="utf-8").split("# 9C2 QA4:")[1]
)
SUITE = """
import pytest

@pytest.mark.skipif(True, reason="x is not mounted here (runs in CI)")
def test_moved():
    pass

@pytest.mark.skipif(True, reason="the private pilot set is not here")
def test_private():
    pass
"""


def test_a_ci_only_skip_fails_in_ci(pytester, monkeypatch):
    monkeypatch.setenv("CI", "true")
    pytester.makeconftest(RULE)
    pytester.makepyfile(SUITE)
    result = pytester.runpytest()
    # a skipif runs in the setup phase: it is reported as an error, and the run fails
    result.assert_outcomes(errors=1, skipped=1)
    assert result.ret != 0


def test_outside_ci_it_stays_a_skip(pytester, monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    pytester.makeconftest(RULE)
    pytester.makepyfile(SUITE)
    pytester.runpytest().assert_outcomes(skipped=2)
