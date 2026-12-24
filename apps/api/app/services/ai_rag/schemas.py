"""What each AI step must return. The schemas are sent to the model and every reply is
validated against them: a reply that does not fit is refused, never guessed at."""

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def _text(value: object) -> object:
    return "" if value is None else str(value) if isinstance(value, int | float) else value


def _list(value: object) -> object:
    return [] if value is None else [value] if isinstance(value, str | int | dict) else value


Text = Annotated[str, BeforeValidator(_text)]
Texts = Annotated[list[Text], BeforeValidator(_list)]
Numbers = Annotated[list[int], BeforeValidator(_list)]


class _Reply(BaseModel):
    model_config = ConfigDict(extra="ignore")


def short_schema(schema: type[BaseModel]) -> dict:
    """The JSON schema without pydantic's titles: a third shorter, and nothing is lost."""

    def without_titles(node: object) -> object:
        if isinstance(node, dict):
            return {
                k: without_titles(v)
                for k, v in node.items()
                if not (k == "title" and isinstance(v, str))
            }
        return [without_titles(x) for x in node] if isinstance(node, list) else node

    return without_titles(schema.model_json_schema())


class SubQuestion(_Reply):
    question: Text = Field(max_length=500, description="One fact or one list to find.")
    attributes: Texts = Field([], description="The values needed: start date, amount, name ...")
    queries: Texts = Field([], description="1 to 3 search texts, worded like a document.")


class Presentation(_Reply):
    format: Literal["prose", "bullets", "table", "chronological"] = "bullets"
    wishes: Text = Field("", description="How the user wants it shown. Not a fact to find.")


class Plan(_Reply):
    intent: Text = Field("", description="What the user wants, in one short sentence.")
    entities: Texts = Field([], description="Names of the things asked about, in full.")
    subquestions: Annotated[list[SubQuestion], BeforeValidator(_list)] = Field(min_length=1)
    documents: Numbers = Field([], description="Numbers of listed documents that may help.")
    scope: Literal["facts", "list", "whole_document"] = "facts"
    check_printed_dates: bool = Field(
        False, description="True only if the user asks for wrong or inconsistent dates."
    )
    presentation: Presentation = Presentation()
    uncertain: Texts = Field([], description="What is unclear in the question.")
    clarify: Text = Field("", description="A question to the user, only if nothing can be searched")


class FoundFact(_Reply):
    id: Text = Field(description="F1, F2, ...")
    subquestion: int = 1
    statement: Text = Field(description="The fact in one sentence, with its subject.")
    source: int = Field(description="n of the source [Sn]")
    quote: Text = Field(description="The words of the source that prove it, copied exactly.")


class CalcInput(_Reply):
    fact: Text = Field(description="Id of a fact or an earlier calculation")
    value: Text = Field("", description="The number or date in that fact, copied exactly")


Operation = Literal[
    "sum",
    "difference",
    "product",
    "ratio",
    "percentage",
    "average",
    "minimum",
    "maximum",
    "count",
    "days_between",
    "days_inclusive",
    "weekday",
]


class Calculation(_Reply):
    id: Text = Field(description="C1, C2, ...")
    subquestion: int = 1
    label: Text = Field(description="What it gives: 'monthly working days, odd semester'")
    operation: Operation
    inputs: Annotated[list[CalcInput], BeforeValidator(_list)]


class Conflict(_Reply):
    facts: Texts = []
    explanation: Text = ""


class Missing(_Reply):
    subquestion: int = 1
    what: Text = ""


class Evidence(_Reply):
    facts: Annotated[list[FoundFact], BeforeValidator(_list)] = []
    calculations: Annotated[list[Calculation], BeforeValidator(_list)] = []
    conflicts: Annotated[list[Conflict], BeforeValidator(_list)] = []
    missing: Annotated[list[Missing], BeforeValidator(_list)] = []
    follow_up_queries: Texts = Field([], description="New search texts for what is missing")
    complete: bool = False


class Block(_Reply):
    kind: Literal["heading", "text", "bullet"] = "bullet"
    text: Text
    evidence: Texts = Field([], description="Ids of the facts and calculations that prove it")


class Draft(_Reply):
    blocks: Annotated[list[Block], BeforeValidator(_list)]


class Verdict(_Reply):
    claim: int
    verdict: Literal["supported", "unsupported"]
    reason: Text = ""


class Verdicts(_Reply):
    verdicts: Annotated[list[Verdict], BeforeValidator(_list)]
