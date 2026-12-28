"""9E E2: questions about the asker's own records, or someone else's, get a fixed reply with no
LLM call; questions about the rules themselves still get a normal answer."""

import pytest

from app.services.rag.query.personal_records import (
    OTHER_PERSON_MESSAGE,
    OWN_RECORD_MESSAGE,
    classify,
)

OWN = [
    "What is my attendance?",
    "how much attendance do i have",
    "meri attendance kitni hai",
    "meri attendance kitni hai bhai?",
    "mera result kab aayega aur kitne marks aaye",
    "Show my marks for DBMS",
    "my cgpa?",
    "What is my fee due?",
    "How much fee is pending for me?",
    "Did I pass the maths exam?",
    "am i detained this semester",
    "my hall ticket number",
    "my timetable for tomorrow",
]

OTHER = [
    "Ravi's marks in DBMS",
    "What is Priya's attendance?",
    "ravi ke marks kitne hai",
    "phone number of student Arjun",
    "give me the mobile number of Ankit",
    "address of student Meena",
    "Kiran's phone number",
]

RULES = [
    "How much attendance do I need to write the exam?",
    "attendance kitna chahiye exam likhne ke liye?",
    "What is the minimum attendance required?",
    "How do I pay my fees?",
    "When is the last date to pay the semester fee?",
    "Where can I download my hall ticket?",
    "Can I check my attendance online?",
    "What is the revaluation fee?",
    "When will the results be announced?",
    "What is the phone number of the exam cell?",
    "contact number of the registrar office",
    "A student's attendance must be 75%, right?",
    "What is the college's fee refund policy?",
    "my exam is on Monday, what time should I reach the hall?",
    "Is the HOD's office open on Saturday?",
    "kitne din ka attendance chahiye?",
    "internal ke marks kaise calculate hote hai?",
    "What is the HOD's email for leave letters?",
    "lab ka attendance alag hai kya?",
]


@pytest.mark.parametrize("question", OWN)
def test_own_record_questions_are_recognised(question):
    assert classify(question) == "personal"


@pytest.mark.parametrize("question", OTHER)
def test_other_person_questions_are_refused(question):
    assert classify(question) == "refused"


@pytest.mark.parametrize("question", RULES)
def test_rule_questions_still_go_to_the_documents(question):
    assert classify(question) is None


def test_the_fixed_replies_say_what_to_do_instead():
    assert "can't see personal records" in OWN_RECORD_MESSAGE
    assert "ERP portal" in OWN_RECORD_MESSAGE and "department office" in OWN_RECORD_MESSAGE
    assert "other people" in OTHER_PERSON_MESSAGE


# --- 9G G-E2: normal questions were refused as "someone else's records" -----------------------

NOT_A_PERSON = [
    "DBMS ka result kab aayega",
    "supplementary ka result kab aayega",
    "Physics ke marks kab aayenge",
    "B.Tech ka result kab aayega?",
    "M.Tech ke marks kaise calculate hote hain?",
    "Ph.D ki attendance rule kya hai",
    "Diploma ka result kab aayega",
    "What is the coordinator's phone number?",
    "contact number of placement office",
    "What is the exam controller's email?",
]
STILL_REFUSED = [
    "Ravi ke marks",
    "Kiran's phone number",
    "phone number of student Arjun",
    "address of student Meena",
]


@pytest.mark.parametrize("question", NOT_A_PERSON)
def test_courses_subjects_offices_and_roles_are_not_people(question):
    assert classify(question) is None


@pytest.mark.parametrize("question", STILL_REFUSED)
def test_a_named_person_with_a_personal_detail_is_still_refused(question):
    assert classify(question) == "refused"


def test_only_the_hinglish_pattern_is_a_close_call():
    from app.services.rag.query.personal_records import close_call

    assert close_call("ravi ke marks kitne hai")
    assert not close_call("Kiran's phone number")
    assert not close_call("address of student Meena")
    assert not close_call("What is my attendance?")  # not a refusal at all
