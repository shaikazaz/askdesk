"""9E E1: profile options, user profiles and a document's "applies to"."""

from app.services.documents.profiles import (
    AppliesTo,
    Profile,
    ProfileOptions,
    applies_label,
    applies_of,
    audience,
    fit,
    options_of,
    profile_note,
    profile_of,
    programme_in_question,
    with_question,
)

OPTIONS = ProfileOptions(programmes=["CSE", "ECE", "ME", "Civil"])


def test_bad_option_values_are_dropped():
    raw = {
        "profile_options": {
            "programmes": ["CSE", "", 5, "CSE", "<script>"],
            "years": [1, "2", 9, True],
            "levels": ["UG", "XX"],
        }
    }
    opts = options_of(raw)
    assert opts.programmes == ["CSE"]
    assert opts.years == [1]
    assert opts.levels == ["UG"]
    assert options_of(None) == ProfileOptions()


def test_profile_and_applies_parse_safely():
    assert profile_of({"programme": "ECE", "year": 2, "level": "UG", "asked": True}) == Profile(
        "ECE", 2, "UG", True
    )
    assert profile_of({"year": "2", "level": "PhD"}) == Profile()
    assert applies_of(None).everyone
    assert applies_of({"programmes": ["ECE"], "years": [2]}) == AppliesTo(["ECE"], [2], [])


def test_labels_say_who_a_document_is_for():
    assert applies_label(AppliesTo()) is None
    assert applies_label(AppliesTo(["ECE"], [2], [])) == "For ECE, 2nd year"
    assert applies_label(AppliesTo(["ECE", "EEE"], [], ["UG"])) == "For ECE and EEE, UG"
    assert audience(AppliesTo(["ME"], [], [])) == "ME students"
    assert audience(AppliesTo(["CSE", "ECE", "ME"], [1, 2], [])) == (
        "CSE, ECE and ME 1st and 2nd year students"
    )


def test_sources_for_the_same_students_share_one_line():
    from types import SimpleNamespace

    from app.services.rag.generation.answer import audience_notes

    me, ece = AppliesTo(["ME"], [], []), AppliesTo(["ECE"], [], [])
    cited = [SimpleNamespace(n=n, applies=a) for n, a in ((4, me), (6, me), (7, ece))]
    assert audience_notes(cited, Profile("ECE", 2), {4: 1, 6: 2, 7: 3}) == [
        "Sources 1 and 2 are for ME students, not ECE.",
        "Source 3 is for ECE students.",
    ]


def test_fit():
    ece2 = Profile("ECE", 2)
    assert fit(AppliesTo(), ece2) == "everyone"
    assert fit(AppliesTo(["ECE"], [], []), ece2) == "match"
    assert fit(AppliesTo(["ECE"], [2], []), ece2) == "match"
    assert fit(AppliesTo(["ME"], [], []), ece2) == "other"
    assert fit(AppliesTo(["ECE"], [3], []), ece2) == "other"
    assert fit(AppliesTo(["ECE"], [], []), Profile()) == "unknown"
    assert fit(AppliesTo(["ECE"], [], ["PG"]), ece2) == "unknown"  # level not given


def test_a_branch_named_in_the_question_wins_for_that_question():
    assert programme_in_question("lab exam dates for ECE?", OPTIONS) == "ECE"
    assert programme_in_question("ece wale ka lab exam kab hai", OPTIONS) == "ECE"
    assert programme_in_question("Is there a Civil field trip?", OPTIONS) == "Civil"
    assert programme_in_question("When is the exam?", OPTIONS) is None
    assert programme_in_question("Some theme for the fest", OPTIONS) is None  # "me" inside a word
    # "ME" is also the word "me": an everyday word counts only in capitals
    assert programme_in_question("tell me the lab exam date", OPTIONS) is None
    assert programme_in_question("When is the ME lab exam?", OPTIONS) == "ME"
    assert with_question(Profile("CSE", 2), "lab exam for ECE", OPTIONS) == Profile("ECE", 2)


def test_profile_note_for_the_llm():
    assert profile_note(Profile()) is None
    note = profile_note(Profile("ECE", 2, "UG"))
    assert note.startswith("The student asking is in ECE UG 2nd year.")
