"""Read-only ComfyUI receipts for one already approved local prompt.

Persist the confirmed ID before polling. Resume by that ID after a restart.
This adapter never submits, interrupts a shared queue, writes a file or takes
a URL from ComfyUI. The caller owns authorization and a single import receipt.
"""
from dataclasses import dataclass, field
from hashlib import sha256
from http.client import HTTPConnection, HTTPException, IncompleteRead
import json
import logging
import os
from pathlib import Path
import re
import struct
import time
from typing import Literal
from urllib.parse import urlencode

from desk import SIZES, check, safe_name
from movie_edit import SHOT_LIMIT
from vision_images import IMAGE_TYPES, validate_image


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_LEAF = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_. -]{0,109}")
_HISTORY_LIMIT = 2 * 1024 * 1024
_POLL_LIMIT = 120
_READ_RETRIES = 3
_QUEUE_CHECK_INTERVAL = 180
_LOG = logging.getLogger(__name__)
_TIMEOUT = "Relay could not confirm the render in time. Check this ID again before submitting another render."
_STALLED = ("ComfyUI has no history or queue entry for this render after a second check. "
            "Recheck the original prompt ID before submitting another render.")
_DISCONNECTED = "Lost the connection to ComfyUI. Recheck this prompt ID before submitting another render."
_UNRESOLVED = "Relay could not verify this render. Check the original ComfyUI job before submitting another."
_STOP = "Relay stopped checking this job. ComfyUI may still be rendering."
_VIDEO = "Expected one self-contained silent H.264 MP4 from ComfyUI."
_DURATION = "The rendered video does not match the requested duration. Check the original ComfyUI job."
_FRAMES = {(16,1):17, (16,5):80, (16,10):160, (24,5):120}  # Keep the original 17-frame preview.


def _supported(video, seconds, fps):
    if type(fps) is not int:
        return False
    if seconds is None:
        return fps == 16
    return video is True and type(seconds) is int and (fps,seconds) in _FRAMES


class _WrongDuration(ValueError):
    pass


def _boxes(data):
    """Bounded ISO BMFF boxes at one known depth. No recursion or external references."""
    items = {}
    pos = 0
    while pos < len(data):
        check(pos+8 <= len(data) and len(items)<64, _VIDEO)
        size,kind = struct.unpack_from(">I4s", data, pos)
        check(8 <= size <= len(data)-pos and kind not in items, _VIDEO)
        items[kind] = data[pos+8:pos+size]
        pos += size
    return items


def _rows(box, columns):
    check(len(box)>=8 and box[:4]==bytes(4), _VIDEO)
    count = int.from_bytes(box[4:8],"big")
    check(1<=count<=4096 and len(box)==8+4*columns*count, _VIDEO)
    return tuple(struct.iter_unpack(">"+columns*"I",box[8:]))


def _configuration(data):
    """The stock MP4 writer uses an avc1 description with four-byte NAL lengths."""
    check(len(data)>=78 and data[:8]==bytes(7)+b"\1", _VIDEO)
    width,height = struct.unpack_from(">HH",data,24)
    check(0<width<=4096 and 0<height<=4096, _VIDEO)
    config = _boxes(data[78:])[b"avcC"]
    check(len(config)>=7 and config[0]==1 and config[4]&3==3, _VIDEO)
    pos = 5
    for kind,mask in ((7,31),(8,255)):  # sequence and picture parameter sets
        count = config[pos]&mask
        pos += 1
        check(count>0, _VIDEO)
        for _ in range(count):
            size = int.from_bytes(config[pos:pos+2],"big")
            pos += 2
            check(2<=size<=len(config)-pos and config[pos]&31==kind, _VIDEO)
            pos += size
    return width,height


def _clock(header):
    """Read an MP4 movie or media header's timescale and duration in ticks."""
    check(header[0] in (0,1), _VIDEO)
    if header[0]==1:
        return struct.unpack_from(">IQ",header,20)
    return struct.unpack_from(">II",header,12)


def _duration(movie, track, media, count, timing, seconds, *, fps=16):
    """Match both the samples and advertised playback time, without trusting a filename or graph."""
    rate,ticks = _clock(media[b"mdhd"])
    movie_rate,movie_ticks = _clock(movie[b"mvhd"])
    header = track[b"tkhd"]
    check(header[0] in (0,1), _VIDEO)
    track_ticks, = struct.unpack_from(">Q",header,28) if header[0] else struct.unpack_from(">I",header,20)
    # Movie clocks can round a fractional preview up by one tick.
    if (count!=_FRAMES[fps,seconds] or not rate or not movie_rate or ticks*fps!=count*rate
            or any(delta*fps!=rate for _,delta in timing) or movie_ticks!=track_ticks
            or not 0<=movie_ticks*fps-count*movie_rate<fps):
        raise _WrongDuration(_DURATION)


def _samples(table, payload, offset):
    """Cross-check timing, chunk and sample tables against each length-prefixed sample."""
    sizes = table[b"stsz"]
    check(len(sizes)>=12 and sizes[:4]==bytes(4), _VIDEO)
    fixed,count = struct.unpack_from(">II",sizes,4)
    check(1<=count<=4096 and len(sizes)==(12 if fixed else 12+4*count), _VIDEO)
    timing = _rows(table[b"stts"],2)
    check(sum(n for n,_ in timing)==count and all(n and t for n,t in timing), _VIDEO)
    chunks = _rows(table[b"stco"],1)
    runs = _rows(table[b"stsc"],3)
    check(runs[0][0]==1 and len(chunks)<=count, _VIDEO)
    sample = pos = 0
    for i,(first,number,index) in enumerate(runs):
        end = runs[i+1][0] if i+1<len(runs) else len(chunks)+1
        check(first<end<=len(chunks)+1 and 1<=number<=count and index==1, _VIDEO)
        for chunk in range(first-1,end-1):
            check(chunks[chunk][0]==offset+pos and sample+number<=count, _VIDEO)
            for _ in range(number):
                size = fixed or struct.unpack_from(">I",sizes,12+sample*4)[0]
                stop = pos+size
                check(size>=6 and stop<=len(payload), _VIDEO)
                picture = False
                units = 0
                while pos<stop:
                    units += 1
                    check(units<=128 and pos+5<=stop, _VIDEO)
                    length = struct.unpack_from(">I",payload,pos)[0]
                    pos += 4
                    kind = payload[pos]&31
                    check(1<=length<=stop-pos and not payload[pos]&128 and 1<=kind<=12, _VIDEO)
                    picture |= kind==5 or (sample!=0 and kind==1)
                    pos += length
                check(picture, _VIDEO)
                sample += 1
    check(sample==count and pos==len(payload), _VIDEO)
    return count,timing


def validate_video(raw, *, seconds=None, fps=16, movie_shot=False):
    """Check the stock non-fragmented MP4 structure, without decoding or playing media.

    ComfyUI's video_types.py writes one PyAV H.264 stream with faststart.
    Box and codec registry: https://mp4ra.org/registered-types/codecs
    """
    limit = SHOT_LIMIT if movie_shot and seconds == 5 else SIZES
    check(type(raw) is bytes and 0<len(raw)<=limit, _VIDEO)
    check(_supported(True,seconds,fps), _DURATION)
    try:
        top = _boxes(memoryview(raw))
        check(next(iter(top),None)==b"ftyp" and top.keys()<={b"ftyp",b"free",b"moov",b"mdat"}
              and len(top[b"ftyp"])>=8 and top[b"ftyp"][:4] in (b"isom",b"iso2",b"mp41",b"mp42"), _VIDEO)
        movie = _boxes(top[b"moov"])
        check(len(movie[b"mvhd"])>=100 and b"mvex" not in movie, _VIDEO)
        track = _boxes(movie[b"trak"])
        check(len(track[b"tkhd"])>=84, _VIDEO)
        media = _boxes(track[b"mdia"])
        check(media[b"hdlr"][8:12]==b"vide" and len(media[b"mdhd"])>=24, _VIDEO)
        info = _boxes(media[b"minf"])
        refs = _boxes(info[b"dinf"])[b"dref"]
        one = bytes(7)+b"\1"
        check(refs[:8]==one and _boxes(refs[8:])=={b"url ":one[4:]}, _VIDEO)
        table = _boxes(info[b"stbl"])
        descriptions = table[b"stsd"]
        check(descriptions[:8]==one, _VIDEO)
        codec = _boxes(descriptions[8:])
        check(set(codec)=={b"avc1"}, _VIDEO)
        size = _configuration(codec[b"avc1"])
        if fps==24:
            check(size==(1280,704), _VIDEO)
        data = top[b"mdat"]
        prefix = list(top)[:list(top).index(b"mdat")]
        count,timing = _samples(table,data,8+sum(8+len(top[k]) for k in prefix))
        if seconds is not None:
            _duration(movie,track,media,count,timing,seconds,fps=fps)
    except (IndexError,KeyError,struct.error):
        raise ValueError(_VIDEO) from None


@dataclass(frozen=True)
class RenderImage:
    name: str
    subfolder: str
    node_id: str
    seed: int | None
    sha256: str
    raw: bytes = field(repr=False)
    graph_hash: str | None = None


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


def _target(outputs, video=False):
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
            # Stock SaveVideo uses PreviewVideo.as_dict() in comfy_api/latest/_ui.py.
            # Its saved MP4 is also under "images" and marked animated.
            if video:
                animated = output.get("animated")
                check(type(animated) is list and len(animated)==1 and animated[0] is True, _UNRESOLVED)
            safe_name(name, {".mp4"} if video else IMAGE_TYPES)
            check(type(folder) is str and len(folder) <= 160 and folder.count("/") <= 3, _UNRESOLVED)
            if folder:
                for segment in folder.split("/"):
                    _leaf(segment)
                    safe_name(segment + ".png", {".png"})
            target = node_id, name, folder
    check(target, _UNRESOLVED)
    return target


def _seed(graph, node_id, video=False, seconds=None, *, fps=16):
    """Report a seed only on the selected save → decode → sampler chain."""
    check(_supported(video,seconds,fps), _UNRESOLVED)
    if graph is None:
        check(seconds is None, _UNRESOLVED)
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
    if video:
        check(output.get("class_type")=="SaveVideo", _UNRESOLVED)
        params = output["inputs"]
        check(params.get("format")=="mp4" and params.get("format.codec",params.get("codec"))=="h264",
              _UNRESOLVED)
        output = linked(output,"video")
        check(output.get("class_type")=="CreateVideo" and "audio" not in output["inputs"], _UNRESOLVED)
    else:
        check(output.get("class_type") == "SaveImage", _UNRESOLVED)
    decoder = linked(output, "images")
    if video and seconds is not None:
        check(output["inputs"].get("fps")==fps, _UNRESOLVED)
    if video and seconds in (5,10):
        # Both Wan and LTX decode one extra frame. Verify the actual MP4 independently.
        check(decoder.get("class_type")=="ImageFromBatch", _UNRESOLVED)
        trim = decoder["inputs"]
        check(type(trim.get("batch_index")) is int and trim["batch_index"]==0
              and type(trim.get("length")) is int and trim["length"]==_FRAMES[fps,seconds], _UNRESOLVED)
        decoder = linked(decoder,"image")
        check(decoder.get("class_type")=="VAEDecodeTiled", _UNRESOLVED)
    elif decoder.get("class_type") != "VAEDecode":
        check(not video, _UNRESOLVED)
        return None
    sampler = linked(decoder, "samples")
    if fps==24:
        check(node_id=="90" and sampler.get("class_type")=="SamplerCustomAdvanced", _UNRESOLVED)
        start = linked(sampler,"latent_image")
        check(start.get("class_type")=="LTXVImgToVideoInplace"
              and start["inputs"].get("bypass") is False, _UNRESOLVED)
        latent = linked(start,"latent")
        check(latent.get("class_type")=="EmptyLTXVLatentVideo"
              and all(type(v) is int for v in latent["inputs"].values())
              and latent["inputs"]==dict(width=1280,height=704,length=121,batch_size=1), _UNRESOLVED)
        noise = linked(sampler,"noise")
        check(noise.get("class_type")=="RandomNoise", _UNRESOLVED)
        seed = noise["inputs"].get("noise_seed")
        check(type(seed) is int and 0 <= seed < 2**64, _UNRESOLVED)
        return seed
    for kind, field_name in (("KSampler", "seed"), ("KSamplerAdvanced", "noise_seed")):
        if sampler.get("class_type") == kind:
            seed = sampler["inputs"].get(field_name)
            if type(seed) is int and 0 <= seed < 2**64:
                return seed
    return None


def _inspect(prompt_id, port, deadline, cancelled, video=False, seconds=None, *, fps=16, movie_shot=False):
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
    node_id, name, folder = _target(item.get("outputs"),video)
    seed = _seed(graph,node_id,video,seconds,fps=fps)
    query = urlencode({"filename": name, "subfolder": folder, "type": "output"})
    limit = SHOT_LIMIT if movie_shot else SIZES
    content = _get(port, "/view?" + query, limit, deadline, cancelled)
    _remaining(deadline, cancelled)
    if video:
        validate_video(content,seconds=seconds,fps=fps,movie_shot=movie_shot)
    else:
        validate_image(content, Path(name).suffix.lower())
    graph_hash = sha256(json.dumps({"prompt":graph},allow_nan=False).encode()).hexdigest() if graph else None
    image = RenderImage(name, folder, node_id, seed, sha256(content).hexdigest(), content, graph_hash)
    _remaining(deadline, cancelled)
    kind = "video" if video else "image"
    return Receipt("verified", prompt_id, f"Verified one {kind} from this ComfyUI job.", image)


def _in_queue(prompt_id, port, deadline, cancelled):
    """Return None when queue data cannot establish whether the render is present."""
    try:
        queue = _json(_get(port, "/queue", _HISTORY_LIMIT, deadline, cancelled), _HISTORY_LIMIT)
        ids = set()
        for key in ("queue_running", "queue_pending"):
            entries = queue.get(key)
            check(type(entries) is list, _UNRESOLVED)
            for item in entries:
                check(type(item) is list and len(item) >= 2 and _identifier(item[1]), _UNRESOLVED)
                ids.add(item[1])
        return prompt_id in ids
    except (OSError, HTTPException, ValueError, RecursionError):
        return None


def _run(prompt_id, port, offline, cancelled, timeout, interval, video, seconds, *, fps=16, movie_shot=False):
    if not _identifier(prompt_id):
        return Receipt("unresolved", None, _UNRESOLVED)
    if offline or os.getenv("RELAY_OFFLINE") == "1":
        return Receipt("unresolved", prompt_id, "ComfyUI is unavailable in offline mode.")
    if port is None:
        value = os.getenv("RELAY_COMFY_PORT", "8188")
        port = int(value) if re.fullmatch("[0-9]{1,5}", value) else None
    if type(port) is not int or not 1 <= port <= 65535:
        return Receipt("unresolved", prompt_id, "Check the local ComfyUI port.")
    if not _supported(video,seconds,fps) or (movie_shot and (not video or seconds != 5)):
        return Receipt("unresolved", prompt_id, "Choose a supported video duration and frame rate.")
    if not (type(video) is bool and type(timeout) in (int, float) and 0 < timeout <= 3600
            and (interval is None or type(interval) in (int, float) and 0.1 <= interval <= 5)):
        return Receipt("unresolved", prompt_id, "Check the polling time limit.")
    limit = _POLL_LIMIT
    long_poll = interval is not None and timeout>300
    if long_poll:
        interval = max(1,interval)
        limit = int(timeout/interval)+1
    started = time.monotonic()
    deadline = started + timeout
    next_queue_check = started + _QUEUE_CHECK_INTERVAL
    missing = False
    failures = 0
    try:
        for attempt in range(limit):
            try:
                options = {"movie_shot": True} if movie_shot else {}
                result = _inspect(prompt_id,port,deadline,cancelled,video,seconds,fps=fps,**options)
            except (TimeoutError, ConnectionError, IncompleteRead):
                if not long_poll:
                    raise
                # A busy GPU can delay a single read. Discard partial bytes and
                # revisit the same prompt's history within the original deadline.
                _remaining(deadline, cancelled)
                if failures >= _READ_RETRIES:
                    return Receipt("unresolved", prompt_id, _DISCONNECTED)
                failures += 1
            else:
                if result.state != "pending" or interval is None:
                    if result.state == "cancelled":
                        _LOG.info("ComfyUI reported an interrupted render for prompt %s.", prompt_id)
                    elif missing and result.state == "verified":
                        _LOG.info("Verified ComfyUI prompt %s on a receipt retry.", prompt_id)
                    return result
                failures = 0
                if long_poll and video and (missing or time.monotonic() >= next_queue_check):
                    queued = _in_queue(prompt_id, port, deadline, cancelled)
                    _remaining(deadline, cancelled)
                    if queued is False:
                        if missing:
                            _LOG.warning("ComfyUI prompt %s is missing after a receipt retry.", prompt_id)
                            return Receipt("unresolved", prompt_id, _STALLED)
                        _LOG.info("ComfyUI prompt %s is missing. Rechecking its receipt once.", prompt_id)
                    missing = queued is False
                    next_queue_check = time.monotonic() + _QUEUE_CHECK_INTERVAL
            if attempt + 1 >= limit:
                break
            delay = min(interval, _remaining(deadline, cancelled))
            while delay > 0:
                step = min(0.1, delay, _remaining(deadline, cancelled))
                time.sleep(step)
                delay -= step
    except _Stopped:
        return Receipt("cancelled", prompt_id, _STOP)
    except _WrongDuration:
        return Receipt("unresolved", prompt_id, _DURATION)
    except TimeoutError:
        pass
    except (OSError, HTTPException, ValueError, RecursionError):
        return Receipt("unresolved", prompt_id, _UNRESOLVED)
    return Receipt("unresolved", prompt_id, _TIMEOUT)


def check_once(prompt_id, *, port=None, offline=False, cancelled=lambda: False, timeout=6, video=False,
               seconds=None, fps=16) -> Receipt:
    """One history check and, only for a successful result, one output read."""
    return _run(prompt_id, port, offline, cancelled, timeout, None,video,seconds,fps=fps)


def poll(prompt_id, *, port=None, offline=False, cancelled=lambda: False, timeout=30, interval=1, video=False,
         seconds=None, fps=16, movie_shot=False) -> Receipt:
    """Wait for history. Long video polls check for a missing render before timing out."""
    return _run(prompt_id, port, offline, cancelled, timeout, interval,video,seconds,fps=fps,movie_shot=movie_shot)
