"""Calculations for answers: the AI says what to calculate, Python calculates it.

The answer prompt asks the AI to write a tag instead of a result:

    {{calc: 40 - ceil(75% * 40)}}           -> 10
    {{days: 2026-08-03, 2026-11-30}}        -> 119 days (120 counting both dates)
    {{date: 2026-11-30 + 10}}               -> 10.12.2026 (Thursday)
    {{weekday: 2026-11-30}}                 -> Monday

The numbers inside a tag are checked against the sources like every other number of the
answer (services/rag/grounding/grounding.py), so a right sum of invented numbers is not
shown either.
"""

import ast
import datetime as dt
import math
import operator
import re
from fractions import Fraction

from app.services.rag.grounding.datecheck import WEEKDAY_FULL, find_dates

TAG = re.compile(r"\{\{\s*(calc|days|date|weekday)\s*:\s*([^{}]{1,200}?)\s*\}\}", re.I)
_SAID_TWICE = re.compile(r"(\{\{\s*days\s*:[^{}]*\}\})\s*(?:calendar\s+)?days?\b", re.I)
_SHIFT = re.compile(r"([+-])\s*(\d{1,4})\s*(?:days?)?\s*$", re.I)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d)")
_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_ROUNDING = {"ceil": math.ceil, "floor": math.floor}


class CannotCalculate(ValueError):
    """The tag holds something that is not a simple calculation."""


def _value(node: ast.AST) -> Fraction:
    """The value of one part of the expression. Anything but numbers, + - * / and rounding is
    refused, so text from a document can never run as code."""
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return Fraction(str(node.value))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_value(node.operand)
    if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
        return _OPERATORS[type(node.op)](_value(node.left), _value(node.right))
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in _ROUNDING
        and len(node.args) == 1
    ):
        return Fraction(_ROUNDING[node.func.id](_value(node.args[0])))
    raise CannotCalculate("not a simple calculation")


def arithmetic(expression: str) -> str:
    """ "40 - ceil(75% * 40)" -> "10"."""
    text = _THOUSANDS.sub("", expression).replace("\u00d7", "*").replace("\u00f7", "/")
    text = _PERCENT.sub(r"(\1/100)", text.replace("\u2212", "-"))
    try:
        value = _value(ast.parse(text.strip(), mode="eval").body)
    except (SyntaxError, ZeroDivisionError, OverflowError) as exc:
        raise CannotCalculate(str(exc)) from exc
    if value.denominator == 1:
        return f"{value.numerator:,}"
    decimals = max([len(d) for d in re.findall(r"\.(\d+)", text)] or [0])
    result = f"{float(value):,.2f}"
    return result if decimals >= 2 else result.rstrip("0")  # money keeps its two decimals


def days_between(text: str) -> str:
    dates = [found.day for found in find_dates(text)]
    if len(dates) != 2:
        raise CannotCalculate("needs two dates")
    days = abs((dates[1] - dates[0]).days)
    return f"{days} day{'' if days == 1 else 's'} ({days + 1} counting both dates)"


def shifted_date(text: str) -> str:
    dates, shift = find_dates(text), _SHIFT.search(text)
    if len(dates) != 1 or shift is None or shift.start() < dates[0].end:
        raise CannotCalculate("needs a date and a number of days")
    days = int(shift[1] + shift[2])
    day = dates[0].day + dt.timedelta(days=days)
    return f"{day.strftime('%d.%m.%Y')} ({WEEKDAY_FULL[day.weekday()]})"


def weekday_of(text: str) -> str:
    dates = find_dates(text)
    if len(dates) != 1:
        raise CannotCalculate("needs one date")
    return WEEKDAY_FULL[dates[0].day.weekday()]


_CALCULATIONS = {
    "calc": arithmetic,
    "days": days_between,
    "date": shifted_date,
    "weekday": weekday_of,
}


def can_calculate(text: str) -> bool:
    """Can every tag of this text be calculated?"""
    try:
        fill_in(text, strict=True)
    except CannotCalculate:
        return False
    return True


def fill_in(text: str, *, strict: bool = False) -> str:
    """The text with every tag replaced by its result. A tag that cannot be calculated becomes
    "(not calculated)", or raises CannotCalculate when strict."""

    def result(match: re.Match[str]) -> str:
        try:
            return _CALCULATIONS[match[1].lower()](match[2])
        except CannotCalculate:
            if strict:
                raise
            return "(not calculated)"

    return TAG.sub(result, _SAID_TWICE.sub(r"\1", text))
