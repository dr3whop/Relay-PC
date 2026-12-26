"""Scripted in-memory HTTP and time only. Never connect to a ComfyUI service."""
from hashlib import sha256
from http.client import HTTPResponse, IncompleteRead, RemoteDisconnected
from io import BytesIO
import json
import os
import struct
from types import SimpleNamespace
from unittest import TestCase, mock

import comfy_receipts as receipts
import ltx_auto
from tests.test_vision_images import raster
from tests.test_comfy_auto import _IMAGE
from tests.test_ltx_auto import _ltx


ID = "fake-comfy-id"
IMAGE = {"filename": "Relay 001.png", "subfolder": "batch/first", "type": "output"}
GRAPH = {
    "2": {"class_type": "KSampler", "inputs": {"seed": 99}},
    "3": {"class_type": "KSampler", "inputs": {"seed": 2**61 + 1}},
    "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0]}},
    "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0]}},
}
PNG = raster()
VIDEO = {"filename":"Relay_00001_.mp4","subfolder":"","type":"output"}
VIDEO_GRAPH = GRAPH | {
    "9":{"class_type":"CreateVideo","inputs":{"images":["8",0],"fps":16}},
    "10":{"class_type":"SaveVideo","inputs":{"video":["9",0],"format":"mp4","format.codec":"h264"}},
}


def video_history(graph=VIDEO_GRAPH):
    return history(prompt=[0,ID,graph,{},["10"]],
                   outputs={"10":{"images":[VIDEO],"animated":[True]}})


def timed_graph(seconds):
    return VIDEO_GRAPH | {
        "3":{"class_type":"KSamplerAdvanced","inputs":{"noise_seed":123}},
        "7":{"class_type":"VAEDecodeTiled","inputs":{"samples":["3",0]}},
        "8":{"class_type":"ImageFromBatch","inputs":{"image":["7",0],"batch_index":0,"length":seconds*16}},
    }


def ltx_history():
    graph = ltx_auto.build(_ltx(), "Wide landscape", 2**52+1, _IMAGE)
    return history(prompt=[0,ID,graph,{},["90"]],
                   outputs={"90":{"images":[VIDEO],"animated":[True]}})


def structure(*, extra=b"", width=32, height=32, offset=32, samples=None, reference=1, frames=1, fps=16):
    """Non-decodable box-layout test bytes with one chunk of dummy markers."""
    def word(n):
        return struct.pack(">I",n)
    def box(tag,content):
        return word(8+len(content))+tag+content
    def row(tag,*values):
        return box(tag,word(0)+word(1)+b"".join(map(word,values)))
    ftyp = box(b"ftyp",b"isom"+bytes(4)+b"isomavc1")
    data = box(b"mdat",(word(2)+b"\x65\0")*frames)
    avcc = box(b"avcC",b"\x01\0\0\0\xff\xe1\0\x02\x67\0\x01\0\x02\x68\0")
    avc1 = box(b"avc1",word(0)+word(1)+bytes(16)+struct.pack(">HH",width,height)+bytes(50)+avcc)
    stsd = box(b"stsd",word(0)+word(1)+avc1)
    stbl = box(b"stbl",stsd+row(b"stts",frames,1024)+row(b"stco",offset)+row(b"stsc",1,frames,1)
               +box(b"stsz",word(0)+word(0)+word(frames if samples is None else samples)+word(6)*frames))
    dinf = box(b"dinf",box(b"dref",word(0)+word(1)+box(b"url ",word(reference))))
    clock = bytes(12)+word(fps*1024)+word(frames*1024)
    media = box(b"mdia",box(b"mdhd",clock+bytes(4))+box(b"hdlr",bytes(8)+b"vide")+box(b"minf",dinf+stbl))
    track = box(b"trak",box(b"tkhd",bytes(20)+word(frames*1024)+bytes(60))+media)
    return ftyp+data+box(b"moov",box(b"mvhd",clock+bytes(80))+track+extra)


def history(**fields):
    item = {
        "prompt": [0, ID, GRAPH, {}, ["9"]],
        "status": {"status_str": "success", "completed": True,
                   "messages": [["execution_success", {"prompt_id": ID}]]},
        "outputs": {"9": {"images": [IMAGE]}},
    }
    return {ID: item | fields}


def wire(body):
    """Use the real HTTP parser over bytes, including the last chunk boundary."""
    chunk = f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n"
    stream = BytesIO(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + chunk)
    response = HTTPResponse(SimpleNamespace(makefile=lambda _: stream))
    response.begin()
    return response


class Response(BytesIO):
    def __init__(self, data, status=200, **headers):
        super().__init__(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.status = status
        self.getheader = headers.get


class ComfyReceiptTests(TestCase):
    def setUp(self):
        self.now = 0
        self.replies, self.calls, self.connections = [], [], []
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="0", RELAY_COMFY_PORT="8188"))
        self.enterContext(mock.patch.object(receipts, "HTTPConnection", side_effect=self.connect))
        self.enterContext(mock.patch.object(receipts, "time",
                                          SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep)))

    def sleep(self, seconds):
        self.assertTrue(0 <= seconds <= 0.1)
        self.now += seconds

    def connect(self, host, port, *, timeout):
        self.assertEqual(host, "127.0.0.1")
        self.assertTrue(0 < timeout <= 3)
        connection = mock.Mock()
        connection.request.side_effect = lambda method, path, **kw: self.calls.append((port, method, path))
        connection.getresponse.side_effect = [self.replies.pop(0)]
        self.connections.append(connection)
        return connection

    def tearDown(self):
        for connection in self.connections:
            connection.close.assert_called_once_with()
        for _, method, path in self.calls:
            self.assertEqual(method, "GET")
            self.assertTrue(path in ("/history/" + ID, "/queue") or path.startswith("/view?filename="))
        self.assertEqual(self.replies, [])

    def once(self, *values, **options):
        self.replies.extend(item if isinstance(item, (Response, HTTPResponse, Exception)) else Response(item)
                            for item in values)
        return receipts.check_once(ID, **options)

    def test_video_requires_explicit_opt_in_and_correct_save_chain(self):
        raw=structure()
        self.assertEqual(self.once(video_history()).state,"unresolved")
        self.assertEqual(self.once(history(),video=True).state,"unresolved")
        result=self.once(video_history(),raw,video=True)
        self.assertEqual(result.state,"verified")
        self.assertEqual(result.image.node_id,"10")
        self.assertEqual(result.image.seed,2**61+1)
        self.assertEqual(result.image.raw,raw)
        self.assertEqual(result.image.sha256,sha256(raw).hexdigest())
        self.assertEqual(self.calls[-1][-1],"/view?filename=Relay_00001_.mp4&subfolder=&type=output")
        self.assertEqual(self.once(video_history(),PNG,video=True).state,"unresolved")

    def test_video_rejects_audio_branch_duplicate_outputs_and_untrusted_names(self):
        for node,key,value in (("10","format","webm"),("10","format.codec","av1"),
                               ("9","audio",["2",0]),("9","images",["3",0]),("10","video",["8",0])):
            item=VIDEO_GRAPH[node]
            graph=VIDEO_GRAPH|{node:item|{"inputs":item["inputs"]|{key:value}}}
            self.assertEqual(self.once(video_history(graph),video=True).state,"unresolved")
        for values in ([VIDEO,VIDEO],[VIDEO|{"filename":"../outside.mp4"}],
                       [VIDEO|{"type":"temp"}],[VIDEO|{"filename":"other.webm"}]):
            response=video_history()
            response[ID]["outputs"]["10"]["images"]=values
            self.assertEqual(self.once(response,video=True).state,"unresolved")
        for flags in (None,False,[1],[False],[]):
            response=video_history()
            response[ID]["outputs"]["10"]["animated"]=flags
            self.assertEqual(self.once(response,video=True).state,"unresolved")
        self.assertTrue(all("/history/" in call[2] for call in self.calls))

    def test_requested_duration_checks_the_trim_chain_and_mp4_playback(self):
        preview = self.once(video_history(),structure(frames=17),video=True,seconds=1)
        self.assertEqual(preview.state,"verified")
        for seconds in (5,10):
            graph = timed_graph(seconds)
            result = self.once(video_history(graph),structure(frames=seconds*16),video=True,seconds=seconds)
            self.assertEqual((result.state,result.image.seed),("verified",123))
            for raw in (structure(frames=17),structure(frames=seconds*16+1),
                        structure(frames=seconds*16,fps=8),structure(frames=seconds*8,fps=8)):
                result = self.once(video_history(graph),raw,video=True,seconds=seconds)
                self.assertEqual(result.state,"unresolved")
                self.assertIn("duration",result.message)
                self.assertIsNone(result.image)

    def test_duration_must_match_history_before_downloading(self):
        for options in (dict(seconds=5),dict(video=True,seconds=True),dict(video=True,seconds=7)):
            self.assertEqual(receipts.poll(ID,**options).state,"unresolved")
        self.assertFalse(self.calls)
        for node,key,value in (("8","batch_index",1),("8","batch_index",False),("8","length",160),
                               ("8","image",["7",1]),("9","fps",24),("9","images",["7",0])):
            graph = timed_graph(5)
            graph[node] = graph[node] | {"inputs":graph[node]["inputs"] | {key:value}}
            self.assertEqual(self.once(video_history(graph),video=True,seconds=5).state,"unresolved")
        self.assertEqual(self.once(video_history(),video=True,seconds=5).state,"unresolved")
        self.assertTrue(all("/history/" in call[2] for call in self.calls))

    def test_ltx_requires_five_seconds_at_24_and_preserves_the_wan_default(self):
        raw = structure(frames=120,fps=24,width=1280,height=704)
        response = ltx_history()
        self.replies.extend([Response({}),Response(response),Response(raw)])
        result = receipts.poll(ID,video=True,seconds=5,fps=24,timeout=3600)
        self.assertEqual(result.state,"verified")
        self.assertEqual((result.image.node_id,result.image.seed),("90",2**52+1))
        graph = response[ID]["prompt"][2]
        self.assertEqual(result.image.graph_hash,sha256(json.dumps({"prompt":graph}).encode()).hexdigest())
        self.assertEqual(self.once(response,video=True,seconds=5).state,"unresolved")
        wan = structure(frames=80,width=1280,height=720)
        receipts.validate_video(wan,seconds=5)
        self.assertEqual(self.once(video_history(timed_graph(5)),wan,video=True,seconds=5).state,"verified")

    def test_size_allowance_is_only_for_verified_private_movie_shots(self):
        raw = structure(frames=120,fps=24,width=1280,height=704)
        padding = 9*1024*1024
        large = raw + struct.pack(">I4s",padding,b"free") + bytes(padding-8)
        with self.assertRaises(ValueError):
            receipts.validate_video(large,seconds=5,fps=24)
        self.replies.extend([Response(ltx_history()),Response(large)])
        result = receipts.poll(ID,video=True,seconds=5,fps=24,movie_shot=True)
        self.assertEqual((result.state,result.image.sha256),("verified",sha256(large).hexdigest()))
        with self.assertRaises(ValueError):
            receipts.validate_video(large,seconds=1,movie_shot=True)

    def test_invalid_cadences_do_not_open_a_connection_or_bypass_clock_checks(self):
        raw = structure(frames=120,fps=24,width=1280,height=704)
        for fps,seconds in ((24,1),(24,10),(24,None),(24,5.0),(24.0,5),(30,5),(True,1),({},5)):
            with self.subTest(fps=fps,seconds=seconds):
                self.assertEqual(receipts.poll(ID,video=True,seconds=seconds,fps=fps).state,"unresolved")
                with self.assertRaises(ValueError):
                    receipts.validate_video(raw,seconds=seconds,fps=fps)
        self.assertEqual(receipts.check_once(ID,fps=24,seconds=5).state,"unresolved")
        self.assertFalse(self.calls)

    def test_ltx_rejects_false_geometry_frame_counts_clocks_and_oversize_media(self):
        shape = dict(frames=120,fps=24,width=1280,height=704)
        for change in (dict(width=832),dict(height=720),dict(frames=121),dict(fps=16),
                       dict(frames=80,fps=16),dict(frames=125,fps=25)):
            with self.subTest(change=change):
                result = self.once(ltx_history(),structure(**(shape|change)),video=True,seconds=5,fps=24)
                self.assertEqual(result.state,"unresolved")
        raw = structure(**shape)
        for box,offset in ((b"stts",12),(b"mdhd",12),(b"mdhd",16),(b"tkhd",20),(b"mvhd",16)):
            modified = bytearray(raw)
            modified[raw.index(box)+4+offset+3] ^= 1
            with self.assertRaisesRegex(ValueError,"duration"):
                receipts.validate_video(bytes(modified),seconds=5,fps=24)
        large = Response(raw,**{"Content-Length":str(8*1024*1024+1)})
        self.assertEqual(self.once(ltx_history(),large,video=True,seconds=5,fps=24).state,"unresolved")

    def test_ltx_validates_seed_path_and_frame_source_before_fetching_output(self):
        for kind,key,value in (("RandomNoise","noise_seed",True),("RandomNoise","noise_seed",2**64),
                               ("SamplerCustomAdvanced","noise",["12",1]),("VAEDecodeTiled","samples",["12",0]),
                               ("CreateVideo","fps",16),("CreateVideo","audio",["7",0]),
                               ("ImageFromBatch","length",121),("LTXVImgToVideoInplace","bypass",True),
                               ("EmptyLTXVLatentVideo","height",720),("EmptyLTXVLatentVideo","length",120),
                               ("EmptyLTXVLatentVideo","batch_size",True)):
            with self.subTest(kind=kind,key=key,value=value):
                response = ltx_history()
                graph = response[ID]["prompt"][2]
                item = next(n for n in graph.values() if n["class_type"]==kind)
                item["inputs"][key] = value
                self.assertEqual(self.once(response,video=True,seconds=5,fps=24).state,"unresolved")
        self.assertEqual(self.once(video_history(timed_graph(5)),video=True,seconds=5,fps=24).state,"unresolved")
        self.assertTrue(all("/history/" in call[2] for call in self.calls))

    def test_mp4_duration_requires_consistent_sample_media_track_and_movie_clocks(self):
        raw = structure(frames=80)
        for box,offset in ((b"stts",12),(b"mdhd",12),(b"mdhd",16),(b"tkhd",20),(b"mvhd",16)):
            with self.subTest(box=box,offset=offset):
                modified = bytearray(raw)
                modified[raw.index(box)+4+offset+3] ^= 1
                with self.assertRaisesRegex(ValueError,"duration"):
                    receipts.validate_video(bytes(modified),seconds=5)

    def test_silent_video_checks_track_codec_references_and_sample_boundaries(self):
        raw=structure()
        for invalid in (None, b"", PNG, raw[:-1], raw+b"x", b"\0\0\0\0"+raw[4:],
                        structure(width=0), structure(offset=0), structure(samples=4097),
                        structure(reference=0), structure(extra=b"\0\0\0\x08trak"),
                        raw.replace(b"vide",b"soun"),raw.replace(b"avc1",b"av01"),
                        raw.replace(b"avcC",b"junk"),raw.replace(b"\x65\0",b"\x06\0"),
                        raw.replace(b"mdat\0\0\0\x02",b"mdat\0\0\0\x08")):
            with self.assertRaises(ValueError):
                receipts.validate_video(invalid)
        with mock.patch.object(receipts,"SIZES",len(raw)-1),self.assertRaises(ValueError):
            receipts.validate_video(raw)

    def test_extended_poll_applies_only_to_an_explicit_long_timeout(self):
        for args in (dict(video=1),dict(timeout=3601)):
            self.assertEqual(receipts.poll(ID,**args).state,"unresolved")
        self.assertFalse(self.calls)
        for video in (False,True):
            self.replies.extend(Response({}) for _ in range(121))
            self.replies.extend([Response(video_history() if video else history()),
                                 Response(structure() if video else PNG)])
            result=receipts.poll(ID,video=video,timeout=3600)
            self.assertEqual(result.state,"verified")

    def test_long_poll_recovers_consecutive_history_reads_and_resets_after_valid_pending(self):
        self.replies.extend([TimeoutError(), RemoteDisconnected(), ConnectionRefusedError(), Response({}),
                             ConnectionAbortedError(), Response(history()), Response(PNG)])
        result = receipts.poll(ID, port=8197, timeout=3600)
        self.assertEqual((result.state,result.prompt_id,result.image.raw),("verified",ID,PNG))
        self.assertEqual(self.calls[:-1],[(8197,"GET","/history/"+ID)]*6)
        self.assertAlmostEqual(self.now,5)

    def test_long_video_poll_discards_partial_output_and_rechecks_history_first(self):
        raw = structure()
        self.replies.extend([Response(video_history()), IncompleteRead(raw[:30]),
                             Response(video_history()), Response(raw)])
        result = receipts.poll(ID, video=True, timeout=3600)
        self.assertEqual((result.state,result.image.raw),("verified",raw))
        self.assertEqual([path for _,_,path in self.calls],
                         ["/history/"+ID,"/view?filename=Relay_00001_.mp4&subfolder=&type=output"]*2)

    def test_missing_video_retries_the_same_receipt_once_then_reports_a_stall(self):
        queue = dict(queue_running=[[1, "another-job"]], queue_pending=[])
        self.replies.extend(Response(item) for item in ({}, {}, queue, {}, queue))
        with mock.patch.object(receipts, "_QUEUE_CHECK_INTERVAL", 0.5):
            with self.assertLogs(receipts.__name__, level="INFO") as logs:
                result = receipts.poll(ID, video=True, timeout=3600)
        self.assertEqual((result.state, result.prompt_id, result.image), ("unresolved", ID, None))
        self.assertIn("no history or queue entry", result.message)
        self.assertEqual([path for _, _, path in self.calls],
                         ["/history/" + ID, "/history/" + ID, "/queue", "/history/" + ID, "/queue"])
        self.assertEqual(len(logs.output), 2)
        self.assertTrue(all(ID in line for line in logs.output))

    def test_video_completed_between_queue_snapshot_and_retry_is_verified(self):
        queue = dict(queue_running=[], queue_pending=[])
        raw = structure()
        self.replies.extend(Response(item) for item in ({}, {}, queue, video_history(), raw))
        with mock.patch.object(receipts, "_QUEUE_CHECK_INTERVAL", 0.5):
            result = receipts.poll(ID, video=True, timeout=3600)
        self.assertEqual((result.state, result.prompt_id, result.image.raw), ("verified", ID, raw))
        self.assertEqual(sum(path == "/queue" for _, _, path in self.calls), 1)

    def test_queued_video_or_unavailable_queue_does_not_trigger_a_retry(self):
        for queue in (dict(queue_running=[], queue_pending=[[1, ID]]),
                      dict(queue_running=[[1, ID]], queue_pending=[]),
                      {"queue_running": []}, Response({}, 503)):
            with self.subTest(queue=queue):
                self.replies.extend([Response({}), Response({}),
                                     queue if isinstance(queue, Response) else Response(queue),
                                     Response(video_history()), Response(structure())])
                with mock.patch.object(receipts, "_QUEUE_CHECK_INTERVAL", 0.5):
                    self.assertEqual(receipts.poll(ID, video=True, timeout=3600).state, "verified")

    def test_long_poll_exhaustion_keeps_confirmed_id_and_stops_after_three_retries(self):
        self.replies.extend(ConnectionResetError() for _ in range(4))
        result = receipts.poll(ID,timeout=3600)
        self.assertEqual((result.state,result.prompt_id,result.image),("unresolved",ID,None))
        self.assertIn("connection",result.message)
        self.assertEqual(len(self.calls),4)
        self.assertAlmostEqual(self.now,3)

    def test_long_poll_recovery_respects_stop_and_does_not_extend_deadline(self):
        self.replies.append(TimeoutError())
        result = receipts.poll(ID,timeout=3600,cancelled=lambda: self.now>0)
        self.assertEqual(result.state,"cancelled")
        self.assertAlmostEqual(self.now,.1)
        def expire(*args):
            self.now += 301
            raise TimeoutError()
        with mock.patch.object(receipts,"_get",side_effect=expire) as get:
            result = receipts.poll(ID,timeout=301)
        self.assertEqual((result.state,result.prompt_id),("unresolved",ID))
        self.assertIn("in time",result.message)
        get.assert_called_once()

    def test_no_retry_for_short_polls_single_checks_bad_http_content_or_wrong_prompt(self):
        self.assertEqual(self.once(TimeoutError(),timeout=3600).state,"unresolved")
        self.replies.append(ConnectionResetError())
        self.assertEqual(receipts.poll(ID,timeout=300).state,"unresolved")
        for response in (Response({},503), Response(b"bad JSON"), Response(history(prompt_id="other")),
                         Response(history(outputs={})), PermissionError()):
            self.replies.append(response)
            self.assertEqual(receipts.poll(ID,timeout=3600).state,"unresolved")
        self.assertEqual(self.now,0)

    def test_acknowledgment_is_pending_and_restart_reads_only_the_saved_prompt(self):
        received = receipts.acknowledge(200, json.dumps({"prompt_id": ID, "number": 0, "node_errors": {}}).encode())
        self.assertEqual((received.state, received.prompt_id, received.image), ("pending", ID, None))
        self.assertEqual(self.once({}).state, "pending")
        saved_id = json.loads(json.dumps({"id": received.prompt_id}))["id"]
        self.replies.extend([Response({}), Response(history()), Response(PNG)])
        result = receipts.poll(saved_id, port=9001, interval=0.5)
        self.assertEqual(result.state, "verified")
        self.assertEqual(result.prompt_id, ID)
        self.assertAlmostEqual(self.now, 0.5)
        self.assertEqual(result.image.raw, PNG)
        self.assertEqual(result.image.sha256, sha256(PNG).hexdigest())
        self.assertEqual((result.image.node_id, result.image.seed), ("9", 2**61 + 1))
        self.assertEqual((result.image.name, result.image.subfolder), ("Relay 001.png", "batch/first"))
        self.assertEqual(self.calls, [(8188, "GET", "/history/" + ID),
                                      (9001, "GET", "/history/" + ID), (9001, "GET", "/history/" + ID),
                                      (9001, "GET", "/view?filename=Relay+001.png&subfolder=batch%2Ffirst&type=output")])

    def test_unknown_submission_or_mismatched_response_does_not_invent_an_id(self):
        for code, data in ((500, b'{"prompt_id":"a"}'), (200, b'{"error":"secret","prompt_id":"bad"}'),
                           (200, b"{}"), (200, b'{"prompt_id":"a","prompt_id":"b"}'),
                           (200, b" " * 150001), (200, b"bad"), (200, None), (200, b'{"prompt_id":"../x"}')):
            result = receipts.acknowledge(code, data)
            self.assertEqual((result.state, result.prompt_id), ("unresolved", None))
            self.assertNotIn("secret", result.message)
        rejected = receipts.acknowledge(400, b'{"error":{"message":"do not forward this"}}')
        self.assertEqual(rejected.state, "failed")
        self.assertNotIn("forward", rejected.message)
        self.assertEqual(self.calls, [])

    def test_invalid_ids_ports_offline_and_precancelled_requests_never_open_a_connection(self):
        for value in (None, {}, [], True, "", "/history/x", "../x", "x%2F", "https://example.invalid",
                      "abc?other", "abc#fragment", "xyz\n", "a" * 129):
            self.assertEqual(receipts.poll(value).state, "unresolved")
        for port in (True, 0, -1, 65536, "8188", "localhost:8188", 8188.5):
            self.assertEqual(receipts.poll(ID, port=port).state, "unresolved")
        for args in (dict(timeout=0), dict(timeout=float("nan")), dict(interval=0), dict(offline=True)):
            self.assertEqual(receipts.poll(ID, **args).state, "unresolved")
        for env in (dict(RELAY_COMFY_PORT="outside.invalid"), dict(RELAY_OFFLINE="1")):
            with mock.patch.dict(os.environ, env):
                self.assertEqual(receipts.poll(ID).state, "unresolved")
        self.assertEqual(receipts.poll(ID, cancelled=lambda: True).state, "cancelled")
        self.assertEqual(self.calls, [])

    def test_history_must_match_id_and_have_unambiguous_success(self):
        for item in ({"other": history()[ID]}, {**history(), "other": {}}, history(prompt_id="other"),
                     history(prompt=[0, "other", GRAPH]), history(prompt=[]), history(status=None),
                     history(status={"status_str": "success", "completed": 1}),
                     history(status={"status_str": "success", "completed": False}),
                     history(status={"status_str": "success", "completed": True,
                                     "messages": [["execution_success", {"prompt_id": "other"}]]}),
                     history(status={"status_str": "success", "completed": True,
                                     "messages": [["execution_error", {}]]}),
                     history(status={"status_str": "error", "completed": False,
                                     "messages": [["execution_success", {}]]}),
                     b'{"fake-comfy-id":{},"fake-comfy-id":{}}', b'{"other":NaN}', b"not json"):
            with self.subTest(item=item):
                result = self.once(item)
                self.assertEqual((result.state, result.image), ("unresolved", None))
        self.assertTrue(all("/history/" in call[2] for call in self.calls))

    def test_failure_or_interrupt_never_fetches_a_partial_image_or_surfaces_raw_diagnostics(self):
        for event, state in (("execution_error", "failed"), ("execution_interrupted", "cancelled")):
            status = {"status_str": "error", "completed": False, "messages": [[event, {"text": "secret"}]]}
            result = self.once(history(status=status))
            self.assertEqual((result.state, result.image), (state, None))
            self.assertNotIn("secret", result.message)
        self.assertEqual(len(self.calls), 2)

    def test_output_location_cannot_escape_into_a_path_input_file_url_or_preview(self):
        invalid = [dict(filename=name) for name in (
            "../a.png", "..\\a.png", "C:\\test.png", "/absolute.png", "page.png:alternate", "a%2fb.png",
            "a&subfolder=x.png", "a?type=input.png", "hidden.txt", "image.svg", ".hidden.png", "NUL.png",
            "bad\u202e.png", "x [input].png", "https://example.invalid/a.png", None, ["name.png"])]
        invalid += [dict(subfolder=folder) for folder in (
            "..", ".", "x/../y", "x/.", "/etc", "x//y", "x\\y", "C:", "x/", "%2e%2e", "NUL", None, [])]
        invalid += [dict(type=kind) for kind in ("temp", "input", "arbitrary", "OUTPUT", None)]
        for fields in invalid:
            with self.subTest(fields=fields):
                result = self.once(history(outputs={"9": {"images": [IMAGE | fields]}}))
                self.assertEqual(result.state, "unresolved")
        self.assertEqual(len(invalid), len(self.calls))

    def test_one_final_output_required_and_preview_is_not_imported(self):
        for outputs in ({}, {"9": {}}, {"9": {"images": [IMAGE, IMAGE]}},
                        {"9": {"images": [IMAGE]}, "2": {"images": [IMAGE]}},
                        {"2": {"images": [IMAGE]}}, {"../../9": {"images": [IMAGE]}}):
            self.assertEqual(self.once(history(outputs=outputs)).state, "unresolved")
        outputs = {"1": {"images": [IMAGE | {"type": "temp"}]}, "9": {"images": [IMAGE | {"subfolder": ""}]}}
        result = self.once(history(outputs=outputs), PNG)
        self.assertEqual((result.state, result.image.subfolder), ("verified", ""))
        self.assertEqual(sum("/view?" in call[2] for call in self.calls), 1)

    def test_no_guess_from_a_different_sampler_dynamic_link_or_out_of_range_seed(self):
        for seed in (True, -1, 2**64, "12", ["2", 0]):
            graph = GRAPH | {"3": {"class_type": "KSampler", "inputs": {"seed": seed}}}
            result = self.once(history(prompt=[0, ID, graph]), PNG)
            self.assertIsNone(result.image.seed)
        advanced = GRAPH | {"3": {"class_type": "KSamplerAdvanced", "inputs": {"noise_seed": 4}}}
        self.assertEqual(self.once(history(prompt=[0, ID, advanced]), PNG).image.seed, 4)

    def test_invalid_oversize_and_truncated_responses_are_never_verified(self):
        for body in (b"", b"<html>", PNG[:-1], raster("JPEG"), Response(PNG, 302, Location="https://example.invalid"),
                     Response(PNG, **{"Content-Length": "99999999"}), Response(PNG, **{"Content-Length": "10"}),
                     Response(PNG, **{"Content-Encoding": "gzip"}), PermissionError()):
            result = self.once(history(), body)
            self.assertEqual((result.state, result.image), ("unresolved", None))
        with mock.patch.object(receipts, "SIZES", 30):
            self.assertEqual(self.once(history(), PNG).state, "unresolved")
        with mock.patch.object(receipts, "_HISTORY_LIMIT", 100):
            self.assertEqual(self.once(history()).state, "unresolved")
        for error in (Response({}, 301), Response({}, 404), TimeoutError(), ConnectionRefusedError()):
            self.assertEqual(self.once(error).state, "unresolved")
        self.assertEqual(self.once(wire(json.dumps(history()).encode()), wire(PNG)).state, "verified")

    def test_empty_history_stops_at_deadline_or_absolute_poll_limit(self):
        self.replies.extend([Response({}), Response({})])
        result = receipts.poll(ID, timeout=0.35, interval=0.2)
        self.assertEqual((result.state, result.prompt_id, result.image), ("unresolved", ID, None))
        self.assertAlmostEqual(self.now, 0.35)
        with mock.patch.object(receipts, "_POLL_LIMIT", 2):
            self.replies.extend([Response({}), Response({})])
            self.assertEqual(receipts.poll(ID, timeout=60).state, "unresolved")
        self.assertEqual(len(self.calls), 4)

    def test_stop_while_waiting_or_validating_never_interrupts_a_shared_queue_or_accepts_an_image(self):
        self.replies.append(Response({}))
        result = receipts.poll(ID, cancelled=lambda: self.now > 0)
        self.assertEqual(result.state, "cancelled")
        self.assertIn("may still", result.message)
        stopped = []
        with mock.patch.object(receipts, "validate_image", side_effect=lambda *_: stopped.append(True)):
            after = self.once(history(), PNG, cancelled=lambda: bool(stopped))
        self.assertEqual((after.state, after.image), ("cancelled", None))
