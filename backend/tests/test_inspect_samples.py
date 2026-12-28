"""The C6 inspection script counts scanned pages and tables without printing any text."""

from scripts.inspect_samples import inspect_file, main
from tests.fixture_builder import Para, build_docx, build_pdf


def test_counts_pages_without_text_and_tables(tmp_path):
    (tmp_path / "scan.pdf").write_bytes(build_pdf([[Para("secret words")], [], []]))
    (tmp_path / "book.docx").write_bytes(build_docx([("table", [["a", "b"], ["c", "d"]])]))
    scan = inspect_file(tmp_path / "scan.pdf")
    assert (scan.pages, scan.pages_without_text) == (3, 2)
    assert inspect_file(tmp_path / "book.docx").tables == 1


def test_output_never_contains_document_text(tmp_path, capsys):
    (tmp_path / "a.pdf").write_bytes(build_pdf([[Para("Ravi 9876543210 secret words")]]))
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-1.4 broken")
    assert main(str(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "secret" not in out and "9876543210" not in out
    assert "broken.pdf: ERROR" in out
    assert "TOTAL: files=2" in out


def test_empty_folder(tmp_path, capsys):
    assert main(str(tmp_path)) == 1
