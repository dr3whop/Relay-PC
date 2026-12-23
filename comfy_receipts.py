"""Read-only ComfyUI receipts for one already approved local prompt.

Persist the confirmed ID before polling. Resume by that ID after a restart.
This adapter never submits, interrupts a shared queue, writes a file or takes
a URL from ComfyUI. The caller owns authorization and a single import receipt.
"""
from dataclasses import dataclass, field
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import time
from typing import Literal
from urllib.parse import urlencode

from desk import SIZES, check, safe_name
from vision_images import IMAGE_TYPES, validate_image


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_LEAF = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_. -]{0,109}")
_HISTORY_LIMIT = 2 * 1024 * 1024
_POLL_LIMIT = 120
_TIMEOUT = "Relay could not confirm the render in time. Check this ID again before submitting another render."
_UNRESOLVED = "Relay could not verify this render. Check the original ComfyUI job before submitting another."
_STOP = "Relay stopped checking this job. ComfyUI may still be rendering."


@dataclass(frozen=True)
class RenderImage:
    name: str
    subfolder: str
    node_id: str
    seed: int | None
    sha256: str
    raw: bytes = field(repr=False)


@dataclass(frozen=True)
class Receipt:
    state: Literal["pending", "verified", "failed", "cancelled", "unresolved"]
    prompt_id: str | None
    message: str
    image: RenderImage | None = None


def _json(raw, limit):
    check(isinstance(raw, bytes) and 0 < len(raw) <= limit, _UNRESOLVED)

    def unique(pairs):
        result = dict(pairs)
        check(len(result) == len(pairs), _UNRESOLVED)
        return result

    def invalid(_):
        raise ValueError(_UNRESOLVED)

    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid)
    check(type(data) is dict, _UNRESOLVED)
    return data


def _identifier(value):
    return type(value) is str and _ID.fullmatch(value) is not None


def acknowledge(http_status, raw_response_bytes) -> Receipt:
    """Interpret the only submission response. Missing acknowledgments are ambiguous."""
    try:
        data = _json(raw_response_bytes, 150_000)
    except (ValueError, RecursionError):
        return Receipt("unresolved", None, _UNRESOLVED)
    prompt_id = data.get("prompt_id")
    if http_status == 400 and data.get("error") and prompt_id is None:
        return Receipt("failed", None, "ComfyUI rejected the workflow. Check the selected workflow and models.")
    if http_status != 200 or not _identifier(prompt_id) or data.get("error"):
        return Receipt("unresolved", None, _UNRESOLVED)
    return Receipt("pending", prompt_id, "ComfyUI accepted the prompt. The image is not yet verified.")


class _Stopped(Exception):
    pass


def _remaining(deadline, cancelled):
    if cancelled():
        raise _Stopped
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def _get(port, path, limit, deadline, cancelled):
    """Fixed IPv4 loopback with no proxy, redirects or response decompression."""
    connection = HTTPConnection("127.0.0.1", port, timeout=min(3, _remaining(deadline, cancelled)))
    try:
        connection.request("GET", path, headers={"Accept-Encoding": "identity", "Connection": "close"})
        with connection.getresponse() as response:
            check(response.status == 200 and response.getheader("Content-Encoding", "identity") == "identity",
                  _UNRESOLVED)
            declared = response.getheader("Content-Length")
            if declared is not None:
                check(re.fullmatch("[0-9]{1,10}", declared) and 0 < int(declared) <= limit
                      and not response.getheader("Transfer-Encoding"), _UNRESOLVED)
            data = bytearray()
            while True:
                _remaining(deadline, cancelled)
                chunk = response.read1(min(65536, limit + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                check(len(data) <= limit, _UNRESOLVED)
            check(declared is None or len(data) == int(declared), _UNRESOLVED)
            return bytes(data)
    finally:
        connection.close()


def _leaf(name):
    check(isinstance(name, str) and _LEAF.fullmatch(name) and ".." not in name
          and name == name.rstrip(" ."), _UNRESOLVED)


def _target(outputs):
    """Only one saved output. Never import a preview, input or arbitrary file."""
    check(type(outputs) is dict and 0 < len(outputs) < 500, _UNRESOLVED)
    target = None
    for node_id, output in outputs.items():
        check(_identifier(node_id) and type(output) is dict, _UNRESOLVED)
        images = output.get("images", [])
        check(type(images) is list and len(images) <= 32, _UNRESOLVED)
        for image in images:
            check(type(image) is dict, _UNRESOLVED)
            if image.get("type") == "temp":
                continue
            check(image.get("type") == "output" and target is None, _UNRESOLVED)
            name, folder = image.get("filename"), image.get("subfolder")
            _leaf(name)
            safe_name(name, IMAGE_TYPES)
            check(type(folder) is str and len(folder) <= 160 and folder.count("/") <= 3, _UNRESOLVED)
            if folder:
                for segment in folder.split("/"):
                    _leaf(segment)
                    safe_name(segment + ".png", {".png"})
            target = node_id, name, folder
    check(target, _UNRESOLVED)
    return target


def _seed(graph, node_id):
    """Report a seed only on the selected SaveImage → VAEDecode → sampler chain."""
    if graph is None:
        return None

    def node(key):
        item = graph.get(key)
        return item if isinstance(item, dict) and isinstance(item.get("inputs"), dict) else {}

    def linked(item, field):
        link = item.get("inputs", {}).get(field)
        if (type(link) is list and len(link) == 2 and _identifier(link[0])
                and type(link[1]) is int and link[1] == 0):
            return node(link[0])
        return {}

    output = node(node_id)
    check(output.get("class_type") == "SaveImage", _UNRESOLVED)
    decoder = linked(output, "images")
    if decoder.get("class_type") != "VAEDecode":
        return None
    sampler = linked(decoder, "samples")
    for kind, field_name in (("KSampler", "seed"), ("KSamplerAdvanced", "noise_seed")):
        if sampler.get("class_type") == kind:
            seed = sampler["inputs"].get(field_name)
            if type(seed) is int and 0 <= seed < 2**64:
                return seed
    return None


def _inspect(prompt_id, port, deadline, cancelled):
    raw = _get(port, "/history/" + prompt_id, _HISTORY_LIMIT, deadline, cancelled)
    _remaining(deadline, cancelled)
    history = _json(raw, _HISTORY_LIMIT)
    _remaining(deadline, cancelled)
    if not history:
        return Receipt("pending", prompt_id, "No final history for this prompt yet.")
    check(set(history) == {prompt_id}, _UNRESOLVED)
    item = history[prompt_id]
    check(type(item) is dict and item.get("prompt_id", prompt_id) == prompt_id, _UNRESOLVED)
    graph = None
    if "prompt" in item:
        prompt = item["prompt"]
        check(type(prompt) is list and len(prompt) >= 3 and prompt[1] == prompt_id
              and type(prompt[2]) is dict and len(prompt[2]) < 500, _UNRESOLVED)
        graph = prompt[2]
    status = item.get("status")
    check(type(status) is dict and type(status.get("completed")) is bool, _UNRESOLVED)
    messages = status.get("messages", [])
    check(type(messages) is list, _UNRESOLVED)
    events = set()
    for message in messages:
        check(type(message) is list and len(message) == 2 and type(message[0]) is str
              and type(message[1]) is dict and message[1].get("prompt_id", prompt_id) == prompt_id, _UNRESOLVED)
        events.add(message[0])
    if status.get("status_str") == "error" and not status["completed"]:
        check("execution_success" not in events, _UNRESOLVED)
        if "execution_interrupted" in events:
            return Receipt("cancelled", prompt_id, "ComfyUI reported an interrupted render.")
        return Receipt("failed", prompt_id, "ComfyUI reported a failed render. Check the workflow and models.")
    check(status.get("status_str") == "success" and status["completed"]
          and events.isdisjoint({"execution_interrupted", "execution_error"}), _UNRESOLVED)
    node_id, name, folder = _target(item.get("outputs"))
    seed = _seed(graph, node_id)
    query = urlencode({"filename": name, "subfolder": folder, "type": "output"})
    content = _get(port, "/view?" + query, SIZES, deadline, cancelled)
    _remaining(deadline, cancelled)
    validate_image(content, Path(name).suffix.lower())
    image = RenderImage(name, folder, node_id, seed, sha256(content).hexdigest(), content)
    _remaining(deadline, cancelled)
    return Receipt("verified", prompt_id, "Verified one image from this ComfyUI job.", image)


def _run(prompt_id, port, offline, cancelled, timeout, interval):
    if not _identifier(prompt_id):
        return Receipt("unresolved", None, _UNRESOLVED)
    if offline or os.getenv("RELAY_OFFLINE") == "1":
        return Receipt("unresolved", prompt_id, "ComfyUI is unavailable in offline mode.")
    if port is None:
        value = os.getenv("RELAY_COMFY_PORT", "8188")
        port = int(value) if re.fullmatch("[0-9]{1,5}", value) else None
    if type(port) is not int or not 1 <= port <= 65535:
        return Receipt("unresolved", prompt_id, "Check the local ComfyUI port.")
    if not (type(timeout) in (int, float) and 0 < timeout <= 300
            and (interval is None or type(interval) in (int, float) and 0.1 <= interval <= 5)):
        return Receipt("unresolved", prompt_id, "Check the polling time limit.")
    deadline = time.monotonic() + timeout
    try:
        for attempt in range(_POLL_LIMIT):
            result = _inspect(prompt_id, port, deadline, cancelled)
            if result.state != "pending" or interval is None:
                return result
            if attempt + 1 >= _POLL_LIMIT:
                break
            delay = min(interval, _remaining(deadline, cancelled))
            while delay > 0:
                step = min(0.1, delay, _remaining(deadline, cancelled))
                time.sleep(step)
                delay -= step
    except _Stopped:
        return Receipt("cancelled", prompt_id, _STOP)
    except TimeoutError:
        pass
    except (OSError, HTTPException, ValueError, RecursionError):
        return Receipt("unresolved", prompt_id, _UNRESOLVED)
    return Receipt("unresolved", prompt_id, _TIMEOUT)


def check_once(prompt_id, *, port=None, offline=False, cancelled=lambda: False, timeout=6) -> Receipt:
    """One history check and, only for a successful result, one image read."""
    return _run(prompt_id, port, offline, cancelled, timeout, None)


def poll(prompt_id, *, port=None, offline=False, cancelled=lambda: False, timeout=30, interval=1) -> Receipt:
    """Wait only for an empty matching history. Never automatically submit again."""
    return _run(prompt_id, port, offline, cancelled, timeout, interval)
