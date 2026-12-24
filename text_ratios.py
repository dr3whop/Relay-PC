"""Strict text arithmetic for percentage questions and mass-based prices.

Consume the entire request. Ignore no qualifications. Never guess a base,
a unit, a part name or a relation between two rows. Non-matches use the
existing chat path. Represent masses in grams and round only the final ratio.
"""
from decimal import Decimal, localcontext, ROUND_HALF_UP
import re

_NUM = r"(?:0|[1-9][0-9]{0,11})(?:[.][0-9]{1,6})?"
_UNIT = r"(?:kilograms?|kg|grams?|g|milligrams?|mg)"
_GRAMS = {"g": Decimal(1), "kg": Decimal(1000), "mg": Decimal("0.001")}
_WORD = r"[a-z][a-z0-9-]{0,24}"
_PART = rf"{_WORD}(?: {_WORD}){{0,3}}"
_SUFFIX = r"(?:[.?] (?:give|show|return) (?:just |only )?(?:the )?percentage and (?:the )?division)?[.?]?"


def _quantity(key, required=False):
    amount = rf"(?P<{key}>{_NUM})"
    units = rf"(?P<{key}unit>{_UNIT})"
    return amount + (rf" *{units}" if required else rf"(?: *{units})?")


_FIRST = _quantity("a")
_SECOND = _quantity("b")
_QUESTIONS = (
    ("share", rf"what (?:percentage|percent) (?:is|was) {_FIRST} (?:of|out of) {_SECOND}"),
    ("share", rf"{_FIRST} (?:is|was) what (?:percentage|percent) of {_SECOND}"),
    ("amount", rf"what (?:is|was) (?P<rate>{_NUM}) *(?:%|percent) of {_FIRST}"),
    ("increase", rf"what (?:is|was) the (?:percentage|percent) increase from {_FIRST} to {_SECOND}"),
    ("decrease", rf"what (?:is|was) the (?:percentage|percent) decrease from {_FIRST} to {_SECOND}"),
)
_STORY = (
    rf"(?:a|an|the) (?P<part>{_PART}) was planned for {_quantity('a', True)} and used {_quantity('b', True)}[.] "
    rf"(?:the )?total extra (?P<material>material|filament|weight) for all (?:parts|items) was {_quantity('total', True)}[.] "
)
_STORIES = (
    ("extra", _STORY + r"what (?:share|percentage|percent) of the (?:total )?extra (?P=material) (?:was|came) from the (?P=part)"),
    ("plan", _STORY + r"what percentage was the (?P=part) over (?:its )?(?:own )?plan"),
    ("plan", rf"(?:a|an|the) (?P<part>{_PART}) was planned for {_quantity('a', True)} and used {_quantity('b', True)}[.] "
             r"what percentage was the (?P=part) over (?:its )?(?:own )?plan"),
)
_PATTERNS = [(kind, re.compile(pattern + (_SUFFIX if kind != "amount" else r"[.?]?")))
             for kind, pattern in _QUESTIONS + _STORIES]


def _number(value):
    return format(value.normalize(), "f") if value else "0"


def _unit(text):
    if text is None:
        return ""
    if text in _GRAMS:
        return text
    return {"gram":"g", "kilogram":"kg", "milligram":"mg"}[text.rstrip("s")]


def _answer(kind, values):
    first = Decimal(values["a"])
    unit = _unit(values["aunit"])
    if kind == "amount":
        rate = Decimal(values["rate"])
        amount = rate * first / 100
        return f"{_number(amount)}{' ' + unit if unit else ''} ({_number(rate)} ÷ 100 × {_number(first)})."

    other = _unit(values["bunit"])
    if bool(unit) != bool(other):
        return None
    second = Decimal(values["b"])
    suffix = ""
    if unit:
        first *= _GRAMS[unit]
        second *= _GRAMS[other]
        suffix = " g"
    if kind == "share":
        numerator, denominator = first, second
    else:
        numerator, denominator = second - first, first
        if kind == "decrease":
            numerator = -numerator
        if numerator < 0:
            return None
        if values.get("total") is not None:
            total = Decimal(values["total"]) * _GRAMS[_unit(values["totalunit"])]
            if kind == "extra":
                denominator = total
                if total and numerator > total:
                    return None
    if not denominator:
        return "The percentage is undefined because the denominator is zero."
    percent = (numerator * 100 / denominator).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{_number(percent)}% ({_number(numerator)}{suffix} ÷ {_number(denominator)}{suffix} × 100)."


_SMALL = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_SPOKEN = {word: str(i) for i, word in enumerate(_SMALL)}
_SPOKEN.update({word: str(10*i) for i,word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(),2)})
_COUNT = rf"(?:{_NUM}|[a-z]+(?: point [a-z]+)?)"
_PRICE = re.compile(rf"(?:use|what (?:is|was) the (?:cost|price) of|how much (?:is|was)) "
                    rf"(?P<mass>{_COUNT}) *(?:kg|kilograms?) at "
                    rf"(?:\$(?P<price>{_NUM})|(?P<spoken>{_COUNT}) dollars?) "
                    rf"(?:a|per) (?:kg|kilo|kilogram)[.?]?")


def _decimal(number):
    if number[0].isdigit():
        return Decimal(number)
    whole, _, digit = number.partition(" point ")
    if whole not in _SPOKEN or digit and digit not in _SMALL[:10]:
        return None
    return Decimal(_SPOKEN[whole] + "." + _SPOKEN.get(digit,"0"))


def calculate(prompt):
    if not isinstance(prompt, str) or len(prompt) > 600 or not prompt.isascii():
        return None
    text = " ".join(prompt.lower().split())
    with localcontext() as context:
        context.prec = 60
        price = _PRICE.fullmatch(text)
        if price:
            mass = _decimal(price["mass"])
            rate = _decimal(price["price"] or price["spoken"])
            if mass is None or rate is None:
                return None
            amount = (mass*rate).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
            return f"${amount:.2f} ({_number(mass)} kg × ${_number(rate)} per kg)."
        for kind, pattern in _PATTERNS:
            match = pattern.fullmatch(text)
            if match:
                return _answer(kind, match.groupdict())
    return None
