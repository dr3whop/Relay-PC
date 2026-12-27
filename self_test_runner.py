"""Run fixed tool-contract fixtures in a disposable no-network AppContainer."""
import json
from pathlib import Path
from shutil import copyfile
from time import monotonic

from capability_registry import TOOLS

_ROOT = Path(__file__).resolve().parent
_WORKER = """\
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from capability_registry import TOOLS, missing_inputs
from checked_planning import select_tools

names = sys.argv[1:]
steps = [{"t": name, "a": {}} for name in names]
fixture = steps[0] if len(steps) == 1 else {"t": "chain", "s": steps}
for route_pass in (1, 2):
    def classify(rules, inputs, fmt):
        assert inputs["available"] == sorted(set(names)) and rules and fmt
        return json.dumps(fixture)

    selected, continued = select_tools("Fixed Relay contract fixture", "", classify,
                                       names=names, route_pass=route_pass)
    assert not continued and [step["tool"] for step in selected] == names
    for name in names:
        contract = TOOLS[name]
        assert contract["purpose"] and contract["scope"] and contract["output"]
        assert contract["parameters"]["type"] == "object"
        assert contract["parameters"]["additionalProperties"] is False
        assert all(link in TOOLS for link in contract["downstream"])
if len(names) == 2:
    assert names[1] in TOOLS[names[0]]["downstream"]
Path("receipt.json").write_text(json.dumps({name: missing_inputs(name, {}) for name in names}),
                               encoding="utf-8")
"""


def run(capability, downstream=None, *, cancelled=lambda: False):
    from gpu_queue import Cancelled
    from tools.disconnected import _environment, _interpreter
    from tools.offline_container import isolated

    if capability not in TOOLS or (downstream and downstream not in TOOLS[capability]["downstream"]):
        raise ValueError("Choose a catalog tool and, for a chain, one of its declared downstream tools.")
    names = [capability, downstream] if downstream else [capability]
    if cancelled():
        raise Cancelled()
    try:
        with isolated() as box:
            python = _interpreter(box.root)
            for name in ("capability_registry.py", "checked_planning.py"):
                copyfile(_ROOT / name, box.root / name)
            worker = box.root / "check_contract.py"
            worker.write_text(_WORKER, encoding="utf-8")
            if cancelled():
                raise Cancelled()
            process = box.start([python, "-I", "-B", worker, *names], _environment(box.root))
            deadline = monotonic() + 8
            while (status := box.wait(process, .1)) is None:
                if cancelled():
                    raise Cancelled()
                if monotonic() >= deadline:
                    raise ValueError("The isolated contract check reached its time limit.")
            if status:
                raise ValueError("The isolated tool contract fixture failed.")
            inputs = json.loads((box.root / "receipt.json").read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError("The Windows AppContainer check could not run.") from error
    return {"result": "passed", "selection_passes": [1, 2], "tools": names,
            "required_inputs_without_fixture_data": inputs,
            "scope": "No-network AppContainer with synthetic selector responses. No capability handlers ran."}


# Fixed invented tasks exercise real routing without retaining or replaying a user's turns.
SHADOW_CASES = (
    ("pc-snapshot", "How hard are the processor and graphics card working right now?", ("pc_health",)),
    ("service-read", "Tell me whether the local LM Studio service answers on its usual port.", ("service_probe",)),
    ("diagnostics-chain", "Check the processor load and GPU temperature, then test the local LM Studio service. Give both results.",
     ("pc_health", "service_probe")),
    ("artifact-chain", 'Validate the JSON {"demo": true}, then draw a flowchart from Draft to Review to Publish.',
     ("validate_config", "diagram")),
    ("design-only", "Create a flat 22 by 18 by 3 mm blank as a downloadable STL.",
     ("stl_cad_generator",)),
    ("ordinary-advice", "Why does printing more slowly sometimes improve the wall finish?", ()),
    ("words-only", "Write just the words for an original song about a quiet morning. Text only.", ()),
)


def replay_routes(studio, model, *, cancelled):
    """Call the production selector on the active model. No selected tool ever runs."""
    from http.client import HTTPException
    from math import ceil
    from time import perf_counter
    from capability_registry import domain_step
    from gpu_queue import Cancelled
    from orchestrator import _classify_utility, _eligible_utilities

    def classify(prompt):
        started = perf_counter()
        try:
            result = _classify_utility(studio, model, prompt, "", _eligible_utilities(), cancelled,
                                       monotonic() + 10, pass_number=1)
            if result is None or result[1]:
                outcome, selected = "invalid", []
            else:
                outcome = "returned"
                selected = [domain_step(step["tool"], step["arguments"])[0] for step in result[0]]
        except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
            outcome, selected = ("timeout" if isinstance(error, TimeoutError) else "unavailable"), []
        if cancelled():
            raise Cancelled()
        return outcome, selected, round((perf_counter() - started) * 1000)

    if cancelled():
        raise Cancelled()
    # Warm the same stable first-pass catalog before timing the fixed cases.
    classify("Explain why short labels are easier to scan.")
    cases = []
    for identifier, prompt, expected in SHADOW_CASES:
        outcome, picked, milliseconds = classify(prompt)
        if outcome == "returned":
            outcome = "match" if picked == list(expected) else "different"
        usage = getattr(studio, "last_route_usage", None)
        cases.append(dict(id=identifier, expected=list(expected), actual=picked,
                          outcome=outcome, milliseconds=milliseconds,
                          **({"usage": usage} if isinstance(usage, dict) and usage else {})))
    chains = [test for test in cases if len(test["expected"]) > 1]
    def p95(rows):
        durations = sorted(row["milliseconds"] for row in rows)
        return durations[ceil(.95 * len(durations)) - 1] if durations else None

    return dict(model=model, cases=cases, passed=sum(case["outcome"] == "match" for case in cases),
                total=len(cases), completedChains=sum(test["outcome"] == "match" for test in chains),
                chains=len(chains), p95Milliseconds=p95(cases), chainP95Milliseconds=p95(chains))
