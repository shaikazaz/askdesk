"""The parts of the AI engine that are plain code: quotes, arithmetic, schemas, providers, the
benchmark table (DECISIONS D90)."""

import json
import uuid

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.evals.engine_benchmark import differences, measures, table
from app.providers.base import ProviderNotAvailableError
from app.providers.chain import DataScope, LLMChain
from app.providers.factory import get_llm_clients
from app.providers.fakes import FakeLLM
from app.providers.openai_compat import OpenAICompatibleLLM
from app.services.ai_rag.calls import json_text
from app.services.ai_rag.integrity import Fact, _supports, calculate, proved_fact
from app.services.ai_rag.schemas import Calculation, Evidence, FoundFact, Plan, Verdicts
from app.services.context import Source

TEXT = "\n".join([
    "Invoice 77",
    "Item: Desk lamp, Price: Rs. 1,250.50, Quantity: 4",
    "Item: Chair, Price: Rs. 3,100.00, Quantity: 2",
    "Payment is due within thirty days, except for public bodies.",
    "Delivered 03.11.2031, returned 09.12.2031.",
])  # fmt: skip


def source(n=1, text=TEXT):
    return Source(n, uuid.uuid4(), uuid.uuid4(), "Invoice 77", "2031-11-02", 1, None, False, text,
                  f"[S{n}] Invoice 77")  # fmt: skip


def prove(quote, statement, n=1):
    found = FoundFact(id="F9", statement=statement, source=n, quote=quote)
    return proved_fact(found, "F1", {1: source()})


# --- quotes --------------------------------------------------------------------------------------


def test_a_quote_brings_its_whole_row_and_title():
    fact = prove("Price: Rs. 1,250.50", "The desk lamp costs Rs. 1,250.50.")
    assert fact.record == "Item: Desk lamp, Price: Rs. 1,250.50, Quantity: 4"
    assert fact.title == "Invoice 77" and fact.id == "F1"


@pytest.mark.parametrize(
    ("quote", "statement"),
    [
        ("Price: Rs. 9,999.00", "The lamp costs Rs. 9,999."),  # not in the source
        ("Price: Rs. 1,250.50", "The lamp costs Rs. 3,100.00."),  # the price of another row
        ("Price: Rs. 1,250.50", "The lamp costs Rs. 1,250.55."),  # one digit is wrong
        ("Item: Desk lamp, Price: Rs. 1,250.51, Quantity: 4", "The lamp costs money."),
        ("Delivered 03.11.2031", "It was delivered on 9 November 2031."),
        ("", "The lamp costs Rs. 1,250.50."),
    ],
)
def test_what_the_source_does_not_say_is_no_fact(quote, statement):
    assert prove(quote, statement) is None


def test_an_unknown_source_is_no_fact():
    assert prove("Price: Rs. 1,250.50", "The lamp costs Rs. 1,250.50.", n=5) is None


def test_a_small_slip_still_finds_its_line():
    fact = prove("Payment is due within 30 days, except for public body", "Due in 30 days.")
    assert fact is None or "thirty days" in fact.record  # never another line
    fact = prove("Payment is due within thirty days except public bodies", "Due in 30 days.")
    assert fact.record.startswith("Payment is due within thirty days")


@pytest.mark.parametrize(
    ("text", "proof", "right"),
    [
        ("on 3 December 2031", "03.12.2031", True),
        ("on 3 December 2031", "03.11.2031 and 12.01.2032", False),
        ("on 12 November 2031", "Day: Wed, October-31: 14, November-31: 5, 12\nYear 2031", True),
        ("on 14 November 2031", "Day: Wed, October-31: 14, November-31: 5, 12\nYear 2031", False),
        ("academic year 2031-2032", "AY 2031-32", True),
        ("4.2 percent", "It rose by 4 to 2 points", False),
        ("no number at all", "", True),
    ],
)
def test_numbers_and_dates_of_a_claim(text, proof, right):
    assert _supports(text, proof) is right


# --- arithmetic ----------------------------------------------------------------------------------

FACTS = {
    "F1": Fact("F1", 1, "s", 1, "Price: Rs. 1,250.50, Quantity: 4"),
    "F2": Fact("F2", 1, "s", 2, "From 28.10.2031 to 05.11.2031"),
    "F3": Fact("F3", 1, "s", 1, "Zero: 0, Small: 3"),
}


def work_out(operation, *inputs, results=None):
    asked = Calculation(
        id="C1", label="x", operation=operation,
        inputs=[{"fact": f, "value": v} for f, v in inputs],
    )  # fmt: skip
    return calculate(asked, "C1", FACTS, results or {})


@pytest.mark.parametrize(
    ("operation", "inputs", "text"),
    [
        ("product", [("F1", "1,250.50"), ("F1", "4")], "1250.5 x 4 = 5002"),
        ("sum", [("F1", "4"), ("F3", "3")], "4 + 3 = 7"),
        ("difference", [("F3", "3"), ("F1", "4")], "4 - 3 = 1"),
        ("percentage", [("F3", "3"), ("F1", "4")], "3 of 4 = 75%"),
        ("average", [("F3", "3"), ("F1", "4")], "(3 + 4) / 2 = 3.5"),
        ("maximum", [("F3", "3"), ("F1", "4")], "maximum of 3, 4 = 4"),
        ("count", [("F1", ""), ("F2", "")], "2 counted"),
        ("weekday", [("F2", "28.10.2031")], "28.10.2031 is a Tuesday"),
        ("days_inclusive", [("F2", "28.10.2031"), ("F2", "05.11.2031")], "= 9 days"),
        ("days_between", [("F2", "28.10.2031"), ("F2", "05.11.2031")], "= 8 days"),
    ],
)
def test_code_does_the_arithmetic(operation, inputs, text):
    assert text in work_out(operation, *inputs).text


@pytest.mark.parametrize(
    ("operation", "inputs"),
    [
        ("sum", [("F1", "5"), ("F3", "3")]),  # 5 stands in no quote
        ("sum", [("F7", "4")]),  # an unknown fact
        ("ratio", [("F1", "4"), ("F3", "0")]),  # divided by zero
        ("weekday", [("F2", "29.10.2031")]),  # a date the quote does not have
        ("days_between", [("F2", "05.11.2031"), ("F2", "28.10.2031")]),  # backwards
        ("days_between", [("F1", "4"), ("F3", "3")]),  # no dates
        ("sum", []),
    ],
)
def test_a_calculation_without_proof_is_refused(operation, inputs):
    assert work_out(operation, *inputs) is None


# --- replies -------------------------------------------------------------------------------------


def test_small_slips_of_a_model_are_read():
    plan = Plan.model_validate(
        {"subquestions": {"question": "fee", "queries": "hostel fee"}, "entities": None, "more": 1}
    )
    assert plan.subquestions[0].queries == ["hostel fee"] and plan.entities == []
    assert json_text('```json\n{"a": {"b": 1}}\n```') == '{"a": {"b": 1}}'


@pytest.mark.parametrize(
    ("schema", "reply"),
    [
        (Plan, {"subquestions": []}),
        (Plan, {"intent": "x"}),
        (Evidence, {"calculations": [{"id": "C1", "label": "x", "operation": "guess"}]}),
        (Verdicts, {"verdicts": [{"claim": 1, "verdict": "maybe"}]}),
    ],
)
def test_a_reply_that_does_not_fit_is_refused(schema, reply):
    with pytest.raises(ValidationError):
        schema.model_validate(reply)


# --- providers -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["openai", "claude"])
def test_a_paid_provider_needs_a_yes(name):
    with pytest.raises(ValidationError, match="ALLOW_PAID_LLM"):
        Settings(_env_file=None, LLM_PROVIDERS=name)
    settings = Settings(_env_file=None, LLM_PROVIDERS=name, ALLOW_PAID_LLM=True)
    with pytest.raises(ProviderNotAvailableError, match="_MODEL is not set"):
        get_llm_clients(settings)


def test_every_provider_can_be_chosen():
    settings = Settings(
        _env_file=None, LLM_PROVIDERS="claude,openai,gemini,ollama", ALLOW_PAID_LLM=True,
        OPENAI_API_KEY="k-1", OPENAI_MODEL="m-1", ANTHROPIC_API_KEY="k-2", CLAUDE_MODEL="m-2",
        GEMINI_API_KEY="k-3",
    )  # fmt: skip
    clients = get_llm_clients(settings)
    assert [c.provider for c in clients] == ["claude", "openai", "gemini", "ollama"]
    assert isinstance(settings.OPENAI_API_KEY, SecretStr) and "k-1" not in repr(settings)
    private = LLMChain(clients).clients_for(DataScope(uuid.uuid4(), is_public_demo=False))
    assert "gemini" not in [c.provider for c in private]  # the privacy rule stays


@pytest.mark.parametrize(
    ("provider", "model", "kind"),
    [
        ("ollama", "m", "json_schema"),
        ("openai", "m", "json_schema"),
        ("groq", "openai/gpt-oss-20b", "json_schema"),
        ("groq", "qwen/other", "json_object"),
        ("claude", "m", None),
    ],
)
async def test_each_provider_is_asked_for_json_in_its_own_way(provider, model, kind):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    llm = OpenAICompatibleLLM(provider=provider, base_url="https://llm.test/v1", model=model,
                              transport=httpx.MockTransport(handler))  # fmt: skip
    schema = {"name": "plan", "schema": Plan.model_json_schema()}
    await llm.complete([{"role": "user", "content": "x"}], json_schema=schema, max_tokens=9)
    assert seen[0].get("response_format", {}).get("type") == kind
    limit = "max_completion_tokens" if provider == "openai" else "max_tokens"
    assert seen[0][limit] == 9 and ("temperature" in seen[0]) is (provider != "openai")


async def test_an_ordinary_call_is_unchanged():
    llm = FakeLLM()
    body = OpenAICompatibleLLM(provider="groq", base_url="https://x.test", model="m")._body(
        [{"role": "user", "content": "x"}], False, {}
    )
    assert "response_format" not in body and llm.provider == "fake"


# --- the benchmark -------------------------------------------------------------------------------


def record(id_, correct, **kw):
    base = {
        "id": id_, "question": f"question {id_}", "answer_type": "answer", "correct": correct,
        "complete": 1.0, "coverage": 0.5, "right_page": True, "unsafe": False, "route": "ai",
        "false_not_found": False, "llm_calls": 4, "prompt_tokens": 1000, "completion_tokens": 500,
        "latency_ms": 2000, "checks": {"engine": "ai"},
    }  # fmt: skip
    return base | kw


def test_the_benchmark_counts_errors_as_wrong_and_unsupported_answers_among_answers():
    records = [
        record("a", True),
        record("b", False, unsafe=True),
        record("c", False, answer_type="error", complete=0.0, checks=None),
        record("d", True, answer_type="not_found", complete=None, coverage=None),
    ]
    m = measures(records, price_in=2.0, price_out=10.0)
    assert m["accuracy (right answers)"] == "50% (4)"
    assert m["unsupported answers (of the answers given)"] == "50% (2)"
    assert m["done by the AI engine itself"] == "3 of 4"  # it gave up once
    assert m["errors"] == "1" and m["AI calls for a question"] == "4.0 (most 4)"
    assert m["estimated cost of 1,000 questions"] == "7.00"  # 1000 x (0.002 + 0.005)
    assert "| accuracy (right answers) | 50% (4) |" in table({"ai": m})
    changed = differences(records, [record("a", False), record("b", False)])
    assert changed == ["- a: right -> wrong (answer): question a"]
