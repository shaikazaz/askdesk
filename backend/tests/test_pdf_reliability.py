"""D106: PDFs of any layout. Every file here is made up; the rules must not depend on one
document. (Columns, borderless tables and OCR of tables have their own files: test_layout.py,
test_tables.py, test_ocr_tables.py.)"""

import re
import uuid
from types import SimpleNamespace

import pytest

from app.services.documents.files import FileRejected, count_pages
from app.services.rag.chunking.chunking import chunk_blocks
from app.services.rag.context.context import Source, build_context, make_label
from app.services.rag.context.reading import about_the_question
from app.services.rag.extraction import quality
from app.services.rag.extraction.ocr import make_ocr
from app.services.rag.extraction.parsing import Block, ParseError, parse_pdf
from app.services.rag.grounding.grounding import ground_answer
from app.services.rag.query.focus import question_parts
from tests.fixture_builder import (
    Draw,
    Grid,
    Para,
    build_pdf,
    build_scanned_pdf,
    merge_pdfs,
    write_at,
)

RULE = [
    "The instructor gives the grade II to a student who was not at the final exam,",
    "if the grade DX was not given before. Such a student may write the exam again",
    "only for a medical reason. The form must reach the office before the exam day.",
    "A form that comes later is not accepted by the office in any case.",
]
LEAVE = "A student may take five days of leave in a semester. The adviser approves it."
TABLE = Grid([["Course", "Credits"], ["Physics", "6"], ["Chemistry", "8"]])
ROWS = ["Course: Physics, Credits: 6", "Course: Chemistry, Credits: 8"]


def text_of(parsed, page=None) -> str:
    return "\n".join(b.text for b in parsed.blocks if page in (None, b.page))


def rows_of(parsed) -> list[str]:
    return [b.text for b in parsed.blocks if b.is_table_row]


def fake_ocr(text: str):
    return lambda page: text


# --- coloured boxes ----------------------------------------------------------------------------


def highlighted(colour: str) -> Draw:
    boxes = [
        f"{colour} rg 72 {697 - 16 * i} 200 14 re f 272 {697 - 16 * i} 190 14 re f"
        for i in range(len(RULE))
    ]
    lines = [write_at(74, 700 - 16 * i, line) for i, line in enumerate(RULE)]
    return Draw("\n".join([*boxes, "0 g", *lines]))


@pytest.mark.parametrize("colour", ["0 1 1", "1 1 0", "1 1 1"])
def test_a_highlighted_paragraph_is_text_and_no_table(colour):
    parsed = parse_pdf(build_pdf([[highlighted(colour)]]))
    assert rows_of(parsed) == []
    assert text_of(parsed) == "\n".join(RULE)


def test_a_ruled_table_with_shaded_cells_is_still_a_table():
    shade = Draw("0.9 g 72 740 300 20 re f 0 g")
    assert rows_of(parse_pdf(build_pdf([[shade, TABLE]]))) == ROWS


def test_table_lines_drawn_as_thin_filled_boxes_are_still_lines():
    lines = [f"72 {y} 300 0.6 re f" for y in (700, 680, 660, 640)]
    lines += [f"{x} 640 0.6 60 re f" for x in (72, 222, 372)]
    cells = [("Course", "Credits"), ("Physics", "6"), ("Chemistry", "8")]
    for i, (a, b) in enumerate(cells):
        lines += [write_at(76, 686 - 20 * i, a), write_at(226, 686 - 20 * i, b)]
    assert rows_of(parse_pdf(build_pdf([[Draw("\n".join(["0 g", *lines]))]]))) == ROWS


# --- turned pages and columns --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("turn", "place"),
    [
        ("0 1 -1 0", lambda i: (100 + 16 * i, 80)),  # from bottom to top
        ("0 -1 1 0", lambda i: (400 - 16 * i, 700)),  # from top to bottom
        ("-1 0 0 -1", lambda i: (540, 100 + 16 * i)),  # upside down
    ],
)
def test_a_turned_page_is_read_upright(turn, place):
    page = Draw("\n".join(write_at(*place(i), line, turn=turn) for i, line in enumerate(RULE)))
    parsed = parse_pdf(build_pdf([[Para(LEAVE)], [page]]))
    assert text_of(parsed, 2) == "\n".join(RULE)
    assert text_of(parsed, 1) == LEAVE
    assert {b.page for b in parsed.blocks} == {1, 2}


def test_two_columns_are_read_one_after_the_other():
    left = ["Books can be kept for two", "weeks. A late book costs", "five rupees for each day."]
    right = ["The reading hall is open", "until ten at night. Bags", "stay outside the hall."]
    ops = [write_at(72, 700 - 16 * i, t) for i, t in enumerate(left * 3)]
    ops += [write_at(330, 700 - 16 * i, t) for i, t in enumerate(right * 3)]
    text = " ".join(text_of(parse_pdf(build_pdf([[Draw("\n".join(ops))]]))).split())
    assert "A late book costs five rupees for each day." in text
    assert "until ten at night. Bags stay outside the hall." in text


# --- the status of every page --------------------------------------------------------------------


def test_every_page_of_a_mixed_file_gets_a_status():
    pdf = merge_pdfs(
        build_pdf([[Para(LEAVE)], []]), build_scanned_pdf([["Notice about the library"], ["x"]])
    )
    texts = iter(["", "The library is closed on Sunday.", ""])  # empty page, scan, faint scan
    parsed = parse_pdf(pdf, ocr=lambda page: next(texts))
    assert [(r.page, r.status, r.method) for r in parsed.reports] == [
        (1, quality.OK, "text"),
        (2, quality.OK, "ocr"),
        (3, quality.OK, "ocr"),
        (4, quality.UNREADABLE, "ocr"),
    ]
    assert parsed.reports[1].notes == ["The page is empty."]
    stored = quality.summary(parsed.reports)
    assert stored["counts"] == {"ok": 3, "unreadable": 1}
    assert [p["page"] for p in stored["pages"]] == [2, 4]


def test_a_scan_without_ocr_is_named_and_not_hidden():
    pdf = merge_pdfs(build_pdf([[Para(LEAVE)]]), build_scanned_pdf([["Notice"]]))
    report = parse_pdf(pdf, ocr=None).reports[1]
    assert (report.status, report.method) == (quality.OCR_REQUIRED, "none")


def test_an_unclear_scan_gets_a_warning():
    noise = "Tne ~ |l ;; x4 q. ,, w ]] rn vv || i1 :: l. zz the"
    report = parse_pdf(build_scanned_pdf([["x"]]), ocr=fake_ocr(noise)).reports[0]
    assert report.status == quality.WARNINGS


def shifted(text: str) -> str:
    """A font with a wrong letter table: every letter is the third one after the right one."""
    return re.sub("[a-w]", lambda m: chr(ord(m[0]) + 3), text.lower())


def test_text_with_a_wrong_letter_table_is_read_by_ocr():
    good = " ".join(RULE)
    pdf = build_pdf([[Para(shifted(good))]])
    parsed = parse_pdf(pdf, ocr=fake_ocr(good))
    assert text_of(parsed) == good
    assert parsed.blocks[0].is_ocr
    assert parse_pdf(pdf).reports[0].status == quality.WARNINGS  # without OCR staff are told


def test_a_list_of_names_is_not_replaced_by_ocr():
    names = "Asha Rao Kiran Das Meera Iyer Vikram Sen Leela Nair Arjun Pillai " * 5
    parsed = parse_pdf(build_pdf([[Para(names)]]), ocr=fake_ocr(names))
    assert not any(b.is_ocr for b in parsed.blocks)


def test_broken_words_and_repeated_passages_get_a_warning():
    broken = quality.PageReport(1)
    quality.check_text(broken, [" ".join("the student may not leave early today" * 3)])
    assert broken.status == quality.WARNINGS
    repeated = quality.PageReport(1)
    quality.check_text(repeated, [f"{n}: {RULE[0]} {RULE[1]}" for n in range(3)])
    assert repeated.status == quality.WARNINGS
    rows = quality.PageReport(1)
    quality.check_text(rows, [LEAVE], [f"{n}: {RULE[0]} {RULE[1]}" for n in range(3)])
    assert rows.status == quality.OK


# --- files that cannot be read -------------------------------------------------------------------


def with_a_password(pdf: bytes) -> bytes:
    lock = b"/Encrypt << /Filter /Standard /V 1 /R 2 /P -4 /O <%s> /U <%s> >> /ID [<00> <00>] " % (
        b"11" * 32,
        b"22" * 32,
    )
    return pdf.replace(b"trailer\n<< ", b"trailer\n<< " + lock)


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (with_a_password(build_pdf([[Para(LEAVE)]])), "password-protected"),
        (b"%PDF-1.4 broken", "may be damaged"),
    ],
)
def test_the_reason_says_what_is_wrong_and_what_to_do(data, reason):
    with pytest.raises(FileRejected, match=reason) as upload:
        count_pages(data, "pdf")
    assert "upload that" in upload.value.message
    with pytest.raises(ParseError, match=reason):
        parse_pdf(data)


# --- pieces: pages, sections, exceptions ---------------------------------------------------------


def pieces(blocks, **limits):
    return chunk_blocks(blocks, min_words=1, **limits)


def test_a_sentence_over_a_page_break_is_whole_on_both_pages():
    first = "Category five may take 36 credits. Students in the last semester may"
    second = "register for 54 credits if the adviser agrees. Other limits stay."
    a, b = pieces([Block(first, 7, "Limits"), Block(second, 8, "Limits")])
    whole = "Students in the last semester may register for 54 credits if the adviser agrees."
    assert whole in a.content and whole in b.content
    assert (a.page, b.page) == (7, 8)
    assert "Other limits" not in a.content and "Category five" not in b.content


def test_an_exception_on_the_next_page_keeps_its_rule():
    rule = "Hostel fees are not returned."
    exception = "However, a student who is ill gets half of the fee."
    for piece in pieces([Block(rule, 1, "Fees"), Block(exception, 2, "Fees")]):
        assert rule in piece.content and exception in piece.content


def test_nothing_is_joined_over_another_section_or_a_finished_sentence():
    done, other = Block("Fees are not returned.", 1, "Fees"), Block("the gate closes", 2, "Gate")
    assert [p.content for p in pieces([done, other])] == [done.text, other.text]
    new = Block("The gate closes at ten.", 2, "Fees")
    assert [p.content for p in pieces([done, new])] == [done.text, new.text]


def test_an_exception_is_not_cut_from_a_long_rule():
    rule = "A student pays " + "the full fee and " * 20 + "the deposit."
    exception = "Except for the final year, " + "where the office decides " * 5 + "alone."
    out = pieces([Block(f"{rule} {exception}", 1, "Fees")], max_tokens=130, overlap_tokens=10)
    assert any(rule in p.content and exception in p.content for p in out)


def test_a_list_that_goes_on_in_the_next_piece_repeats_its_first_line():
    intro = "Leave is not given for:"
    items = [f"({c}) reason {c} " + "with some more words " * 4 for c in "abcdefgh"]
    out = pieces([Block("\n".join([intro, *items]), 1, "Leave")], max_tokens=70, overlap_tokens=5)
    assert len(out) > 2
    assert all(p.content.startswith(intro) for p in out)


def test_page_numbers_and_the_end_of_a_bracket_do_not_cut_the_text():
    def page(n: int, *lines: Para) -> list:
        return [*lines, Draw(write_at(300, 60, str(n)) + "\n" + write_at(72, 40, "Back to index"))]

    pdf = build_pdf(
        [
            page(4, Para("Limits", 18, True), Para("The limit is 48 credits (see the 26th\n")),
            page(5, Para("Senate Meeting) for all students.", bold=True)),
            page(6, Para(LEAVE)),
        ]
    )
    parsed = parse_pdf(pdf)
    assert not re.search(r"^[456]$", text_of(parsed), re.M)
    assert "Back to index" not in text_of(parsed)
    assert {b.section for b in parsed.blocks} == {"Limits"}


# --- what the AI reads, and its page citations ---------------------------------------------------


def hit(content: str, document) -> SimpleNamespace:
    chunk = SimpleNamespace(id=uuid.uuid4(), content=content, page=1, section=None, is_ocr=False)
    return SimpleNamespace(chunk=chunk, document=document)


def test_a_piece_that_says_nothing_new_is_left_out():
    one, two = (
        SimpleNamespace(id=uuid.uuid4(), title=t, doc_date=None, applies_to=None) for t in "AB"
    )
    whole, part = " ".join(RULE), f"{RULE[1]} {RULE[0]}"  # the order differs a little
    assert len(build_context([hit(whole, one), hit(part, one)]).sources) == 1
    assert len(build_context([hit(whole, one), hit(part, two)]).sources) == 2  # another document
    other = part.replace("again", "again in 2027")
    assert len(build_context([hit(whole, one), hit(other, one)]).sources) == 2  # a new fact


def source(n: int, page: int, content: str) -> Source:
    label = make_label(n, "Rules", None, page, None, False)
    return Source(n, uuid.uuid4(), uuid.uuid4(), "Rules", None, page, None, False, content, label)


def test_a_source_number_written_as_a_page_becomes_the_real_page():
    sources = {
        3: source(3, 20, "Category five may take 36 credits in a semester."),
        8: source(8, 41, "Category names and credits are listed in annexure 3."),
    }
    answer = ground_answer("Category five may take 36 credits, page 3 [S3].", sources)
    assert answer.text == "Category five may take 36 credits, page 20 [S3]."
    assert answer.moved_citations == 0
    # a wrong page that is no source number is still a wrong fact
    assert ground_answer("Category five may take 36 credits, page 9 [S3].", sources).kept == 0


LIMITS = """Limits
Table columns: Standing | Credits
Category I | 54 credits
Category II, III, IV | 48 credits
Category V | 36 credits
A student must take 18 credits."""


@pytest.mark.parametrize(
    ("sentence", "kept"),
    [
        ("**Category II**: at most 54 credits [S1].", 0),
        ("**Category II**: at most 48 credits [S1].", 1),
        ("Category V may take 48 credits [S1].", 0),
        ("Category I and II may take 54 and 48 credits [S1].", 1),
        ("Category V must take 18 credits [S1].", 1),  # from the text, not from a row
        ("Categories I to V may take 36 to 54 credits [S1].", 1),
    ],
)
def test_a_number_must_come_from_the_row_that_the_sentence_names(sentence, kept):
    assert ground_answer(sentence, {1: source(1, 21, LIMITS)}).kept == kept


def test_a_definition_cites_the_page_it_stands_on():
    sources = {
        1: source(1, 20, "Category III: a student who has at least one outstanding grade in core "
                  "courses and at most one failed grade in another course of the two preceding "
                  "semesters, and earned 18 credits."),
        2: source(2, 21, "Category III may take 48 credits. A student must register for 18."),
    }  # fmt: skip
    text = (
        "Category III: at least one outstanding grade in core courses, at most one failed grade "
        "in another course of the preceding semesters, and 18 credits earned [S2]."
    )
    assert ground_answer(text, sources).text.endswith("[S1].")
    limit = "Category III may take 48 credits [S2]."
    assert ground_answer(limit, sources).text == limit


def test_an_unrelated_document_takes_no_place_from_the_best_one():
    def found(title, similarity, **more):
        document = SimpleNamespace(id=uuid.uuid4(), title=title, **more)
        return SimpleNamespace(document=document, similarity=similarity)

    best = found("Rules", 0.66)
    everyone = {"programmes": [], "years": [], "levels": []}  # as the website stores it
    near, far = found("Circular", 0.59), found("Calendar", 0.50, applies_to=everyone)
    change = found("Change of the rules", 0.50, amends_id=best.document.id)
    by_words = found("Fees", None)
    branch = found("Lab exams", 0.50, applies_to={"programmes": ["ME"]})
    hits = [best, near, far, change, branch, by_words]
    assert about_the_question(hits, []) == [best, near, change, branch, by_words]
    assert about_the_question(hits, ["Calendar"]) == hits


def test_every_thing_a_question_lists_is_searched_on_its_own():
    question = (
        "Explain the academic categories, their maximum credit limits, whether NP counts as "
        "failure, and the minimum credit requirement. Include page citations."
    )
    assert question_parts(question) == [
        "Explain the academic categories",
        "their maximum credit limits",
        "whether NP counts as failure",
        "the minimum credit requirement",
    ]
    how = "Find every tentative event. Include the event name, the full date, and the office."
    assert question_parts(how) == []
    short = "Explain FR, FF, DX and DR grades. What if a student is ill, "
    short += "misses the exam again, or gets no medical paper?"
    assert question_parts(short)[0] == "Explain FR, FF, DX and DR grades"
    assert question_parts("Is there a class on Monday, 4 January 2027?") == []
    assert question_parts("Rules for OD, ML and leave") == []


@pytest.mark.skipif(not __import__("shutil").which("tesseract"), reason="needs Tesseract")
@pytest.mark.parametrize("turn", [90, 180, 270])
def test_a_scan_that_lies_on_its_side_is_read(turn):
    import io

    from PIL import Image, ImageDraw, ImageFont

    from app.core.config import get_settings

    image = Image.new("L", (1650, 2300), 255)
    draw = ImageDraw.Draw(image)
    for i, line in enumerate([*RULE, LEAVE] * 3):
        draw.text((100, 150 + 60 * i), line[:75], fill=0, font=ImageFont.load_default(size=34))
    out = io.BytesIO()
    image.rotate(turn, expand=True, fillcolor=255).save(out, "PDF", resolution=200)
    text = text_of(parse_pdf(out.getvalue(), ocr=make_ocr(get_settings())))
    assert "only for a medical reason" in text
