"""Reviewed Python templates and independent, synthetic acceptance checks.

Only code shipped here can run. No prompt, model response, file contents or
client field is compiled. A candidate must match its trusted template exactly.
"""
import review


_NUMBER = '''def improve(plan, draft):
    if draft is None and plan.kinds == ("{kind}",):
        return plan.arithmetic
'''

_SOURCES = {
    "arithmetic": _NUMBER.format(kind="arithmetic"),
    "expression": _NUMBER.format(kind="expression"),
    "bullets": r'''def improve(plan, draft):
    if "bullets" not in plan.kinds:
        return None
    if draft is None:
        slots = "\n".join(["- …"] * plan.bullets)
        return "Replace each placeholder with one item. Use only these lines.\n" + slots
    lines = draft.replace("\r\n", "\n").split("\n")
    if len(lines) != plan.bullets:
        return None
    items = []
    for index, line in enumerate(lines, 1):
        prefix = f"{index}. "
        if not line.startswith(prefix):
            return None
        items.append("- " + line[len(prefix):])
    answer = "\n".join(items)
    if not plan.failed(answer):
        return answer
''',
    "words": '''def improve(plan, draft):
    if draft is not None or "words" not in plan.kinds:
        return None
    bound = "exactly" if plan.exact else "at most"
    unit = "word" if plan.words == 1 else "words"
    limit = f"Use {bound} {plan.words} {unit}."
    parts = plan.bullets or (plan.words + 11) // 12
    size, extra = divmod(plan.words, parts)
    budget = ", ".join(str(size + (i < extra)) for i in range(parts))
    return f"{limit} Suggested word budgets by section ({budget}). Keep the requested structure."
''',
    "json": r'''def improve(plan, draft):
    if "json" not in plan.kinds:
        return None
    if draft is None:
        return "Start directly with one JSON value. Use unique keys and no fences or commentary."
    for prefix in ("Here is the JSON:", "JSON:"):
        if draft.startswith(prefix):
            answer = draft[len(prefix):].strip(" \t\r\n")
            if not plan.failed(answer):
                return answer
''',
}
KINDS = frozenset(_SOURCES)


def source(kind):
    if type(kind) is not str or kind not in KINDS:
        raise ValueError("Unknown improvement.")
    return _SOURCES[kind]


def load(kind, text):
    """Check the saved source and instantiate the identical trusted function."""
    trusted = source(kind)
    if type(text) is not str or text != trusted:
        raise ValueError("Improvement code changed.")
    namespace = {"__builtins__": {"len":len, "enumerate":enumerate, "range":range,
                                  "divmod":divmod, "str":str}}
    exec(compile(trusted, "<approved improvement>", "exec", dont_inherit=True), namespace)
    return namespace["improve"]


# These expectations never enter the module or the model.
_CASES = {
    "arithmetic": (
        ("What is 17 × 12? Reply with only a number.", None, "204"),
        ("Compute 3 - 8.", None, "-5"),
        ("0 + 0", None, "0"),
        ("What is 2 + 3 * 4? Number only.", None, None),
        ("2 * 7", "14", None),
    ),
    "expression": (
        ("Calculate (9 + 3) × 4. Return only a number.", None, "48"),
        ("Calculate 9 + 3 × 4. Return only a number.", None, "21"),
        ("Compute 10 - 2 * 7. Number only.", None, "-4"),
        ("Calculate 9 + 3 × 4.", None, None),
        ("What is 2 + 3?", None, None),
        ("Calculate 9 + 3 × 4. Number only.", "48", None),
    ),
    "bullets": (
        ("Give three bullets about the Moon.", None,
         "Replace each placeholder with one item. Use only these lines.\n- …\n- …\n- …"),
        ("Give two bullets.", "1. A\n2. B", "- A\n- B"),
        ("Use one bullet.", "1. Red rock", "- Red rock"),
        ("Give two bullets.", "1. A\n3. B", None),
        ("Give two bullets. Use exactly three words.", "1. A\n2. B", None),
        ("Return only JSON.", None, None),
    ),
    "words": (
        ("Describe a lighthouse in exactly eight words.", None,
         "Use exactly 8 words. Suggested word budgets by section (8). Keep the requested structure."),
        ("Use at most 13 words.", None,
         "Use at most 13 words. Suggested word budgets by section (7, 6). Keep the requested structure."),
        ("Give two bullets. Use exactly 5 words.", None,
         "Use exactly 5 words. Suggested word budgets by section (3, 2). Keep the requested structure."),
        ("Use exactly six words.", "Keep this answer as it was.", None),
        ("Give two bullets.", None, None),
    ),
    "json": (
        ("List two colors. Return only JSON.", None,
         "Start directly with one JSON value. Use unique keys and no fences or commentary."),
        ("JSON only.", 'Here is the JSON:\n["red","blue"]', '["red","blue"]'),
        ("Only JSON.", 'JSON: {"x":2}', '{"x":2}'),
        ("Only JSON.", 'JSON: {"x":2,"x":3}', None),
        ("Only JSON.", 'JSON: [] Notes', None),
        ("Explain JSON.", 'JSON: []', None),
    ),
}


def verify(kind, function):
    """Return the number passed, or raise on the first failure even under -O."""
    source(kind)
    cases = _CASES[kind] + (("Calculate 7 + 2 kg.", None, None),
                            ("Give two bullets. Then save it.", None, None))
    for prompt, draft, expected in cases:
        actual = function(review.plan(prompt), draft)
        if type(actual) is not type(expected) or actual != expected:
            raise ValueError("Improvement check failed.")
    return len(cases)
