"""PC-only temporary text turns. The browser supplies the complete working context."""
import asyncio
import re
import secrets
from threading import Event
from time import monotonic

from starlette.concurrency import run_in_threadpool

from desk import check
from gpu_queue import Cancelled
from model import Studio, visible
import project_spaces
from second_opinion import _loaded


TIMEOUT = 90
SYSTEM = """Answer the user's latest message using only this temporary conversation.
There are no tools, files, saved memories, other chats or external services available.
Use harmless fictional examples and names as ordinary conversation context.
Never claim to have taken actions or saved anything. Return only the answer in plain
text without private reasoning."""
INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]")
HIDDEN = re.compile(r"<(?:/?(?:think|analysis|reasoning|tool_call)\b|\|)", re.I)


def _text(value, limit):
    return isinstance(value, str) and 0 < len(value) <= limit and value.strip() and not INVALID.search(value)


def _messages(data):
    check(isinstance(data, dict) and data.keys() == {"project", "version", "turns", "prompt"},
          "Temporary Chat accepts text messages only.")
    check(_text(data["prompt"], 4000), "Enter a text message up to 4,000 characters.")
    turns = data["turns"]
    check(isinstance(turns, list) and len(turns) <= 8, "Use up to eight previous exchanges.")
    messages = [{"role":"system", "content":SYSTEM}]
    for turn in turns:
        check(isinstance(turn, dict) and turn.keys() == {"prompt", "answer"}
              and _text(turn["prompt"], 4000) and _text(turn["answer"], 6000),
              "Use complete text exchanges in Temporary Chat.")
        messages.extend([{"role":"user", "content":turn["prompt"]},
                         {"role":"assistant", "content":turn["answer"]}])
    messages.append({"role":"user", "content":data["prompt"]})
    check(sum(len(m["content"]) for m in messages[1:]) <= 16000,
          "Shorten this temporary conversation to 16,000 characters.")
    return messages


def _client(core):
    # The isolated engine pins its own listener and issues a private transport.
    if core.offline and isinstance(core.studio, Studio) and hasattr(core.studio, "review_client"):
        client = core.studio.review_client()
        check(client is not core.studio and client.offline, "The private offline model is unavailable.")
        return client
    client = Studio(1234 if core.offline else core.studio.port)
    client.offline, client.token = core.offline, getattr(core.studio, "token", "")
    return client


def _answer(client, instance, messages, cancelled):
    client.budget = 1536
    try:
        reply, reason = client.generate(instance, messages, [], lambda *_: None, cancelled)
        answer = visible(reply["content"])
        if (reason == "stop" and reply.get("role") == "assistant" and not reply.get("tool_calls")
                and not reply.get("function_call") and _text(answer, 6000) and not HIDDEN.search(answer)):
            return answer
    except Exception:
        # Local model errors can include the contents of the request.
        pass
    raise ValueError("The model did not return a complete text answer. Try a shorter question.")


async def respond(core, session, request, data):
    """Call after authenticating a PC request and consuming the JSON body."""
    messages = _messages(data)
    return await respond_messages(core, session, request, data["project"], data["version"], messages)


async def respond_messages(core, session, request, project, version, messages):
    """Generate bounded local text for an already validated, project-scoped request."""
    start = monotonic()
    aborted = Event()
    client = None

    def cancelled():
        return aborted.is_set() or core.stopping.is_set() or monotonic() - start >= TIMEOUT

    def selection():
        with core.lock:
            project_spaces.require_current(core, session, project, version)
            model = core.pref("model")
            check(model, "Select the Chat model in Settings first.")
            return model, core.offline

    def run():
        nonlocal client
        selected = selection()
        with core.gpu.reserve(secrets.token_hex(12), "chat", blocking=False, cancelled=cancelled) as lease:
            client = _client(core)
            instance = _loaded(client, selected[0])

            def recheck():
                check(not lease.cancelled(), "Temporary Chat stopped.")
                check(selection() == selected, "The Chat model changed. Refresh and try again.")

            recheck()
            answer = _answer(client, instance, messages, lease.cancelled)
            recheck()
            return dict(project=project, version=version, model=instance, answer=answer,
                        elapsedMs=int((monotonic() - start) * 1000))

    worker = asyncio.create_task(run_in_threadpool(run))
    disconnected = asyncio.create_task(request.receive())
    try:
        while True:
            remaining = TIMEOUT - (monotonic() - start)
            check(remaining > 0, "Temporary Chat timed out. Try a shorter message.")
            finished, _ = await asyncio.wait([worker, disconnected], timeout=min(.25, remaining),
                                              return_when=asyncio.FIRST_COMPLETED)
            check(disconnected not in finished and not core.stopping.is_set(), "Temporary Chat stopped.")
            if worker in finished:
                return worker.result()
    except Cancelled:
        raise ValueError("Temporary Chat stopped.") from None
    finally:
        disconnected.cancel()
        if not worker.done():
            aborted.set()
            if client is not None:
                client.interrupt()
            worker.cancel()
