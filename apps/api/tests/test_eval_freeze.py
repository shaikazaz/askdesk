"""Frozen test question files (SPEC H1): a test fails if a frozen file changes.

The demo test file is in Git, so CI checks it. The pilot test file is private (never in
Git); it is checked wherever it is mounted (the laptop's Docker setup)."""

import json
import os
from pathlib import Path

import pytest

from app.evals.dataset import frozen_mismatch, sha256_file

_HERE = Path(__file__).resolve()
_CANDIDATES = [Path(os.environ.get("EVALS_DIR", "/evals"))]
if len(_HERE.parents) > 3:
    _CANDIDATES.append(_HERE.parents[3] / "evals")
EVALS = next((c for c in _CANDIDATES if (c / "frozen.json").exists()), _CANDIDATES[0])
PRIVATE = Path(os.environ.get("PRIVATE_EVAL_DIR", "/private_eval"))


def checksums() -> dict:
    return json.loads((EVALS / "frozen.json").read_text(encoding="utf-8"))


@pytest.mark.skipif(not (EVALS / "frozen.json").exists(), reason="evals/ is not mounted here")
def test_the_demo_test_file_is_frozen():
    assert frozen_mismatch(EVALS / "demo_test.jsonl", checksums()) is None


@pytest.mark.skipif(
    not (PRIVATE / "pilot_test.jsonl").exists(), reason="the private pilot set is not here"
)
def test_the_pilot_test_file_is_frozen():
    assert frozen_mismatch(PRIVATE / "pilot_test.jsonl", checksums()) is None


def test_a_changed_file_is_caught(tmp_path):
    path = tmp_path / "x_test.jsonl"
    path.write_text('{"id": "a"}\n', encoding="utf-8")
    frozen = {"x_test.jsonl": sha256_file(path)}
    assert frozen_mismatch(path, frozen) is None
    path.write_text('{"id": "a", "question": "changed"}\n', encoding="utf-8")
    assert "changed after it was frozen" in frozen_mismatch(path, frozen)
    assert "no checksum" in frozen_mismatch(path, {})


def test_windows_line_ends_do_not_change_the_checksum(tmp_path):
    lf, crlf = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    lf.write_bytes(b'{"id": "a"}\n{"id": "b"}\n')
    crlf.write_bytes(b'{"id": "a"}\r\n{"id": "b"}\r\n')
    assert sha256_file(lf) == sha256_file(crlf)


def test_freeze_refuses_a_changed_test_file_unless_refreeze(tmp_path, monkeypatch, capsys):
    # 9G QA3: through freeze.main, with and without --refreeze
    import json

    from app.evals import freeze

    evals = tmp_path / "evals"
    evals.mkdir()
    (evals / "demo_test.jsonl").write_text('{"id": "t-1"}\n', encoding="utf-8")
    monkeypatch.setattr(freeze, "EVALS_DIR", evals)
    monkeypatch.setattr(freeze, "PRIVATE_EVAL_DIR", tmp_path / "private")  # no pilot file
    assert freeze.main([]) == 0  # the first freeze
    first = json.loads((evals / "frozen.json").read_text(encoding="utf-8"))["demo_test.jsonl"]

    (evals / "demo_test.jsonl").write_text('{"id": "t-1", "changed": true}\n', encoding="utf-8")
    assert freeze.main([]) == 1  # refused: the checksum stays
    assert json.loads((evals / "frozen.json").read_text())["demo_test.jsonl"] == first
    assert "CHANGED since it was frozen" in capsys.readouterr().out

    assert freeze.main(["--refreeze"]) == 0  # on purpose
    assert json.loads((evals / "frozen.json").read_text())["demo_test.jsonl"] != first
