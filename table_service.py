"""Authenticated read, separate export and optional offline Python checks."""
import asyncio
from decimal import Decimal
from threading import Event

import analysis_exports
import code_worker
from desk import check
import projects


def dispatch(core, session, data, stopped):
    """All inputs to the worker come from fresh, authorized rows on this PC."""
    project = projects.workspace(True, session)
    check(project == projects.OWNER, "Use Analyze tables in Personal.")
    def cancelled():
        return stopped.is_set() or core.stopping.is_set()

    def run(payload):
        return analysis_exports.dispatch(core, session, project, session.get("_version", 0),
                                         payload, cancelled=cancelled)

    if data.get("op") != "code":
        return run(data)
    check("program" in data, "Enter a short calculation.")
    options = {k:v for k, v in data.items() if k != "program"}
    options["op"] = "analyze"
    original = run(options)
    differences = [Decimal(row["difference"]) for row in original["rows"]]
    check(all(n == n.to_integral_value() and abs(n) <= code_worker.MAX_VALUE for n in differences),
          "This Python check supports whole-number differences up to one billion in either direction.")
    values = [int(n) for n in differences]
    try:
        result = code_worker.check_python(data["program"], values, cancelled=cancelled)
        empty = code_worker.check_python(data["program"], [], cancelled=cancelled)
    except InterruptedError:
        raise ValueError("Python check stopped.") from None
    except TimeoutError:
        raise ValueError("Python check timed out. The table is unchanged.") from None
    check(original == run(options) and not cancelled(), "The selection changed. Analyze the current table again.")
    expected = str(sum(values))
    check(Decimal(expected) == Decimal(original["totals"]["difference"]), "Source totals do not match.")
    return dict(result=result, empty=empty, count=len(values), expected=expected,
                matches=result == expected and empty == "0", sha256=original["sha256"])


async def respond(core, session, request, data):
    """The worker checks Stop at each publication barrier and in its process wait."""
    stopped = Event()
    work = asyncio.create_task(asyncio.to_thread(dispatch, core, session, data, stopped))
    disconnect = asyncio.create_task(request.receive())
    try:
        done, _ = await asyncio.wait([work, disconnect], return_when=asyncio.FIRST_COMPLETED)
        check(disconnect not in done, "Analysis stopped. Check Files for a completed copy.")
        return work.result()
    finally:
        stopped.set()
        disconnect.cancel()
        if not work.done():
            work.cancel()
