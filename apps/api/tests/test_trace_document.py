"""D86: the report that shows what was read, before any AI (app/trace_document.py)."""

import json

from app import trace_document
from tests.fixture_builder import Grid, Para, build_pdf

HEAD = ["Work", "Date", "Day"]


def run(tmp_path, capsys, settings, monkeypatch, *extra, rows=None):
    monkeypatch.setattr(trace_document, "get_settings", lambda: settings)
    rows = rows or [
        ["Start of boiler overhaul", "02.02.2032", "Monday"],
        ["End of boiler overhaul", "10.02.2032", "Monday"],
        ["Fire drill", "31.02.2032", "Tuesday"],
    ]
    path = tmp_path / "plan.pdf"
    path.write_bytes(build_pdf([[Para("Maintenance plan", 16, bold=True), Grid([HEAD, *rows])]]))
    code = trace_document.main([str(path), *extra])
    return code, capsys.readouterr()


def test_the_report_names_pages_columns_and_wrong_dates(tmp_path, capsys, settings, monkeypatch):
    code, out = run(tmp_path, capsys, settings, monkeypatch)
    report = json.loads(out.out)
    assert code == 0
    (page,) = report["pages"]
    assert page["rows"] == 3
    assert page["columns"] == ["Work | Date | Day"]
    assert page["needs_review"] is False
    why = {w["row"].split(":")[0]: w["why"] for w in report["dates_that_look_wrong"]}
    assert set(why) == {"End of boiler overhaul", "Fire drill"}
    assert "it is a Tuesday" in why["End of boiler overhaul"]


def test_the_records_of_a_question_are_shown(tmp_path, capsys, settings, monkeypatch):
    question = "When does the boiler overhaul start and when does the boiler overhaul end?"
    _, out = run(tmp_path, capsys, settings, monkeypatch, "--ask", question)
    (asked,) = json.loads(out.out)["questions"]
    assert asked["answered_by_code"] is True
    assert [r["cells"]["Date"] for r in asked["records"]] == ["02.02.2032", "10.02.2032"]


def test_a_file_that_is_no_pdf_is_reported(tmp_path, capsys, settings, monkeypatch):
    monkeypatch.setattr(trace_document, "get_settings", lambda: settings)
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"not a pdf")
    assert trace_document.main([str(path)]) == 1
    assert "Could not read broken.pdf" in capsys.readouterr().err
