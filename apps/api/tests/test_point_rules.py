"""D97: numbered rules with their penalties, the source of a right number, and who does it.
All texts are invented."""

import uuid
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.ingest.ocr import TesseractOcr, has_unsure_line, sure_text
from app.ingest.parsing import _clean_ocr_line
from app.services.plan import proved
from app.services.point_rules import borrowed_fine, read_point_rules
from app.services.proof import amounts_in, with_proof
from app.services.quoted_rule import right_doer, right_ending, right_line, rule_for
from app.services.short_answer import cleaned, of_named_documents
from app.services.verdict import unsound
from tests.test_grounding import src


def pieces(*parts, title="Library Rules"):
    document = SimpleNamespace(id=uuid.uuid4(), title=title)
    hits = [
        SimpleNamespace(
            document=document,
            chunk=SimpleNamespace(
                id=uuid.uuid4(), content=text, section=section, page=i, chunk_index=i
            ),
        )
        for i, (section, text) in enumerate(parts)
    ]
    return {document.id: hits}


RULES = pieces(
    (
        "LEVEL - 1: Small matters",
        "1. Whistling in the reading\nroom.\n2. Folding the corners of a book.\n"
        "Consequences\n• Imposing a Fine of INR 100/\n• Intimation to the warden",
    ),
    (
        "LEVEL - 2: Serious matters and",
        "Misuse of 1. Willful breakage of a lamp.\n2. Bringing paint, glue, or firecrackers into\n"
        "the hall.\nFor Points 1\n• Paying two times the cost of the lamp",
    ),
    (
        "LEVEL - 2: Serious matters and",
        "3. Participation in a public parade.\n4. Selling borrowed maps.\nFor Point 2\n"
        "• Suspension for five (5) days • Imposing a Fine of INR\n700/-\nFor Points 3 to 4\n"
        "• Suspension for nine (9) days\n• Imposing a Fine of INR 900/-",
    ),
    ("LEVEL - 3: Last", "1. Forgery of a stamp.\nConsequences\n• Expulsion from the library"),
)


def said(question, rules=RULES):
    plan = read_point_rules(question, rules)
    if plan is None:
        return None
    assert proved(plan, {h.chunk.id: h.chunk.content for x in rules.values() for h in x})
    return " | ".join(f.text for f in plan.facts)


@pytest.mark.parametrize(
    ("question", "has", "hasnt"),
    [
        (
            "What is the fine for selling maps?",
            ["Level 2", "point 4", "INR 900/-"],
            ["700", "nine"],
        ),
        ("What is the fine for bringing firecrackers?", ["point 2", "INR 700/-"], ["900"]),
        ("How many days am I suspended for firecrackers?", ["five (5) days"], ["700", "nine"]),
        ("What happens if I whistle in the reading room?", ["INR 100/-", "warden"], ["Level 2"]),
        ("How much must I pay for a broken lamp? Breakage of a lamp", ["two times"], ["900"]),
        ("What is the fine for a protest or public parade?", ["point 3", "INR 900/-"], ["700"]),
        ("Which level is forging a stamp?", ["Level 3"], ["Expulsion"]),
        ("What is the fine for level 1?", ["Level 1", "INR 100/-"], ["900"]),
        ("What is the fine for forging a stamp?", ["no fine is named", "Expulsion"], ["INR"]),
    ],
)
def test_a_point_gets_the_penalty_of_its_own_number(question, has, hasnt):
    text = said(question)
    assert text and all(x in text for x in has), text
    assert not any(x in text for x in hasnt), text


@pytest.mark.parametrize(
    "question",
    [
        "What is the fine for a fire in the hall?",  # "fire" is not "firecrackers"
        "What is the fine for parking a car in the wrong place?",
        "How much is the library fee?",
        "What is the fine for losing a key?",
        "When is the public parade?",
        "Who can sell maps?",
    ],
)
def test_nothing_is_said_about_what_no_point_names(question):
    assert said(question) is None


def test_points_without_a_block_of_their_own_say_nothing():
    rules = pieces(("LEVEL - 1", "1. Humming.\n2. Dancing.\nFor Point 2\n• Fine of INR 50/-"))
    assert said("What is the fine for humming?", rules) is None
    assert "50" in said("What is the fine for dancing?", rules)


# --- the source of a right number ------------------------------------------------------------

STEPS = {
    1: src(1, "A reader aggrieved by the decision may ask the Hall Committee for a"),
    2: src(2, "review of the decision within thirty (30) days from the date of the notice."),
    3: src(3, "The reader shall reply to the letter within three days. No reply costs INR 40."),
}


def test_a_right_number_gets_the_source_that_says_it():
    without = "The review of the decision must be asked for within 30 days of the notice."
    assert with_proof(without, STEPS).endswith("notice [S2].")
    assert with_proof(without[:-1] + " [S1].", STEPS).endswith("notice [S2].")
    assert with_proof("The reader has to reply to the letter within 3 days.", STEPS).endswith(
        "[S3]."
    )


def test_a_sentence_without_a_number_needs_nearly_every_word():
    sources = {
        1: src(1, "In case the keeper is away, a deputy can also approve the reader's slip.")
    }
    close = "When the keeper is away, the deputy can approve the reader's slip."
    assert with_proof(close, sources).endswith("slip [S1].")
    far = "When the keeper is away, the gardener may open the lamp room for a reader."
    assert with_proof(far, sources) == far


@pytest.mark.parametrize(
    "text",
    [
        "The review of the decision must be asked for within 40 days of the notice.",
        "The review of the decision must be asked for within 30 months of the notice.",
        "The reader must not reply to the letter within 3 days.",
        "The parade of the hall band lasts 30 days.",
        "The review of the decision is asked for at the hall.",
        "Not in the documents: the review of the decision within 30 days",
    ],
)
def test_a_number_the_sources_do_not_say_gets_none(text):
    assert with_proof(text, STEPS) == text


def test_a_pointer_to_a_document_is_no_answer():
    text = (
        "The reader has 3 days to reply to the letter. "
        'This is stated in the Rules [S1] where it says, "e.'
    )
    assert with_proof(text, STEPS) == "The reader has 3 days to reply to the letter [S3]."
    kept = "The reply is due in 3 days [S3]."
    assert with_proof(kept, STEPS) == kept


def test_amounts_are_compared_with_their_unit():
    assert amounts_in("thirty (30) days, INR 10,000/-, 75 %") == {
        (30, "day"),
        (10000, "money"),
        (75, "%"),
    }


# --- who does it --------------------------------------------------------------------------------

DESK = [
    src(1, "Cases of level 1 are reported to the Lamp Desk of the hall for action."),
    src(2, "After that, the formal letters shall be issued by the Office of the Keeper."),
    src(3, "Later the slips will be submitted to the office of the Map Dean for a stamp."),
]


def test_the_doer_the_document_names_replaces_another_one():
    question = "Who issues the formal letters?"
    wrong = "The Lamp Desk issues the formal letters [S1]."
    assert "issued by the Office of the Keeper [S2]" in right_doer(wrong, question, DESK)
    right = "The Keeper issues the formal letters [S2]."
    assert right_doer(right, question, DESK) == right
    assert right_doer(wrong, "When are the formal letters issued?", DESK) == wrong
    assert right_doer(wrong, "Who paints the hall doors?", DESK) == wrong


def test_a_name_of_the_next_line_is_corrected():
    desk = [
        src(
            1,
            "The keepers are:\n• Non-Paper clubs / Bands: Keeper - Music\n"
            "• Paper Clubs / Bands: Head of the Map Room\n• Ball Games: Keeper - Lawn\n"
            "• Events of other rooms: Respective Keeper",
        )
    ]
    question = "Who signs the slip for paper club events?"
    fixed = "Paper Clubs / Bands: Head of the Map Room [S1]"
    assert right_line("Keeper - Lawn signs the slip [S1].", question, desk) == fixed
    right = "The Head of the Map Room signs it [S1]."
    assert right_line(right, question, desk) == right
    assert right_line("Keeper - Lawn signs it [S1].", "Who signs for ball games?", desk) != fixed
    unclear = "Keeper - Lawn signs it [S1]."
    assert right_line(unclear, "Who signs the slips of a visitor?", desk) == unclear


def test_a_right_answer_is_not_replaced_because_of_four_small_words():
    right = "A second appeal can be submitted to the Head Keeper [S1]."
    assert right_ending(right, "To whom can I submit a second appeal?", DESK) == right


def test_a_marker_that_opens_a_sentence_goes_to_its_end():
    sources = {1: src(1, "The hall opens at nine and closes at five on every working day.")}
    text = cleaned("[S1] states that the hall opens at nine.", "When does the hall open?", sources)
    assert text == "The hall opens at nine [S1]."


def test_a_no_with_its_source_first_keeps_the_reason():
    sources = {1: src(1, "g) The course should not be from the branch of their study.")}
    reply = "No, from [S1]. The course should not be from the branch of their study."
    text = cleaned(reply, "Can I take a course from my own branch?", sources)
    assert text == "No, the course should not be from the branch of their study [S1]."


def test_the_name_is_corrected_from_the_document_the_answer_cites():
    def of(document_id):
        source = src(2, "The money will be released in the name of the Hall warden.")
        return replace(source, document_id=document_id)

    first = src(1, "A reader may ask for the lamp grant once.")
    wrong = "The lamp grant is released in the name of Hill College [S1]."
    question = "In whose name is the lamp grant for readers released?"
    same = right_ending(wrong, question, [first, of(first.document_id)])
    assert "Hall warden [S2]" in same
    assert right_ending(wrong, question, [first, of(uuid.uuid4())]) == wrong


def test_a_named_document_is_asked_first():
    rules, dates = (
        SimpleNamespace(document=SimpleNamespace(id=i, title=t))
        for i, t in enumerate(["Map Room Handbook", "Yearly Calendar"])
    )
    ranked = [dates, rules]
    assert of_named_documents("Who owns the Map Room Handbook?", ranked) == [rules]
    assert of_named_documents("Who owns the lamps?", ranked) == ranked


# --- reading a stamped page ------------------------------------------------------------------


def tsv(*lines):
    rows = ["header"]
    for i, words in enumerate(lines):
        rows += [f"5\t1\t1\t1\t{i}\t{j}\t0\t0\t1\t1\t{c}\t{w}" for j, (w, c) in enumerate(words)]
    return "\n".join(rows)


def test_a_cell_under_a_stamp_is_read_again_with_only_dark_ink(monkeypatch):
    from PIL import Image

    stamped = tsv([("Cost", 95)], [("SIRO", 20), ("fine", 90)])
    dark = tsv([("Cost", 95)], [("+", 80), ("INR", 90), ("700/-", 91), ("fine", 95)])
    answers = [stamped, dark]
    ocr = TesseractOcr(binary="x")
    monkeypatch.setattr(ocr, "image_text", lambda *a: answers.pop(0))
    assert ocr._cell_text(Image.new("L", (9, 9), 255), 300, "6") == "Cost\n+ INR 700/- fine"
    answers[:] = [dark]  # a clean cell is read once
    assert ocr._cell_text(Image.new("L", (9, 9), 255), 300, "6") == sure_text(dark)
    answers[:] = [stamped, tsv([("Cost", 30)])]  # a pale scan: the first reading stays
    assert ocr._cell_text(Image.new("L", (9, 9), 255), 300, "6") == sure_text(stamped)
    assert has_unsure_line(stamped) and not has_unsure_line(dark)


@pytest.mark.parametrize(
    ("line", "clean"),
    [
        ("e Imposing a fine", "• Imposing a fine"),
        ("« Parents to report", "• Parents to report"),
        ("eat in the hall", "eat in the hall"),
        ("o Lamp clubs: the Keeper", "• Lamp clubs: the Keeper"),
        ("a lamp", "a lamp"),
    ],
)
def test_a_misread_bullet_is_a_bullet_again(line, clean):
    assert _clean_ocr_line(line) == clean


# --- answers that must not be shown ----------------------------------------------------------


def test_a_fine_of_other_points_is_no_answer():
    question = "What is the fine for losing a key?"
    assert borrowed_fine("The fine for losing a key is INR 900/- [S1].", question, RULES)
    assert not borrowed_fine("Tell the warden about the key [S1].", question, RULES)
    assert not borrowed_fine("It costs INR 900/- [S1].", "How much is a new key?", RULES)
    elsewhere = pieces(("5. Keys", "A lost key costs a fine of INR 900/- to be paid at the desk."))
    both = RULES | elsewhere
    assert not borrowed_fine("The fine for a lost key is INR 900/- [S1].", question, both)


@pytest.mark.parametrize(
    ("text", "question", "wrong"),
    [
        ("No, prescribed medicines are permitted, but bring the slip [S1].", "Can I?", True),
        ("Yes, pets are prohibited in the hall [S1].", "Can I bring a pet?", True),
        ("No, pets are allowed only in the garden [S1].", "Can I bring a pet?", False),
        ("No, pets are not allowed [S1].", "Can I bring a pet?", False),
        ("Yes, pets are prohibited [S1].", "Are pets prohibited?", False),
        ("Yes, pets are allowed [S1].", "Can I bring a pet?", False),
    ],
)
def test_a_verdict_against_its_own_reason_is_not_shown(text, question, wrong):
    assert unsound(text, question) is wrong


def test_a_rule_about_another_thing_is_not_quoted():
    rule = [src(1, "The Keeper of the reading hall may start a check of the reading hall at once.")]
    assert rule_for("What is the salary of the Keeper of the reading hall?", rule) == ""
    assert rule_for("Can the Keeper start a check of the reading hall?", rule).endswith("[S1].")
