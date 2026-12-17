"""9E E2: questions about the asker's own records, or someone else's, get a fixed reply with no
LLM call; questions about the rules themselves still get a normal answer."""

import pytest

from app.services.personal_records import (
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
    assert "ERP portal" in OWN_RECORD_MESSAGE and "coordinator" in OWN_RECORD_MESSAGE
    assert "other people" in OTHER_PERSON_MESSAGE
