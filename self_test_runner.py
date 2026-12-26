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
