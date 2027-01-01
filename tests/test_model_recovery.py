"""Real generation client and queue with a synthetic transport and disposable profile."""
import io
import json
import os
from unittest import mock

from model import ORA, Stopped
from tests.test_relay import Base


def response(*events, status=200, stream=True, done=False):
    if stream:
        body=b"".join(b"data: "+json.dumps(event).encode()+b"\n\n" for event in events)
        if done:
            body+=b"data: [DONE]\n\n"
    else:
        body=json.dumps(events[0]).encode()
    reply=io.BytesIO(body)
    reply.status=status
    reply.getheader=lambda *_:"text/event-stream" if stream else "application/json"
    return reply


def delta(finish=None,**values):
    return {"choices":[{"delta":values,"finish_reason":finish}]}


UNLOADED={"error":{"message":"Model is unloaded. PRIVATE_DETAIL"}}
ANSWER=delta("stop",content="Completed.")


class GenerationRecoveryTests(Base):
    def test_rejected_route_schema_retries_the_same_pass_and_caches_the_runtime_limit(self):
        import model

        studio = model.Studio()
        schema = {"type":"json_schema","json_schema":{"name":"relay_route","schema":{"type":"object"}}}
        payloads = []

        def complete(route, payload, *args):
            payloads.append(dict(payload))
            if "response_format" in payload:
                raise model._GenerationError({"message":"Unsupported response format"}, 400)
            return {"choices":[{"finish_reason":"stop","message":{"content":'{"t":"chat"}'}}]}

        with mock.patch.object(studio, "_intent_response", side_effect=complete):
            for _ in range(2):
                reply = studio.classify_tool_intent(studio.primary_model, (), "Return JSON.", {}, schema,
                                                   lambda: False, 999999999)
                self.assertEqual(reply, '{"t":"chat"}')
        self.assertEqual(["response_format" in payload for payload in payloads], [True, False, False])

    def test_route_usage_records_reported_token_counts_per_call(self):
        studio = self.client
        first_usage = {
            "prompt_tokens": 520,
            "completion_tokens": 10,
            "prompt_tokens_details": {"cached_tokens": 480},
            "completion_tokens_details": {"reasoning_tokens": 0},
        }
        second_usage = {
            "prompt_tokens": 527,
            "completion_tokens": 6,
            "completion_tokens_details": {"reasoning_tokens": True},
        }
        choice = {"finish_reason": "stop", "message": {"content": '{"t":"chat"}'}}
        with mock.patch.object(studio, "_intent_response", side_effect=[
            {"choices": [choice], "usage": first_usage},
            {"choices": [choice], "usage": second_usage},
            {"choices": [choice]},
        ]) as intent_response:
            for expected in (
                {"prompt_tokens": 520, "completion_tokens": 10, "cached_tokens": 480, "reasoning_tokens": 0},
                {"prompt_tokens": 527, "completion_tokens": 6},
                {},
            ):
                studio.classify_tool_intent(ORA, (), "Return JSON.", {}, None, lambda: False, 999999999)
                self.assertEqual(studio.last_route_usage, expected)
            for call in intent_response.call_args_list:
                self.assertEqual(call.args[1]["reasoning_effort"], "none")

    def setUp(self):
        super().setUp()
        self.client=self.r.studio
        self.client.offline=False
        self.r.persist("model",ORA)
        self.http=self.enterContext(mock.patch("model.HTTPConnection")).return_value
        self.stages=[]
        self.client.stage=self.stages.append
        self.progress=[]

    def generate(self,*replies,cancelled=lambda:False,messages=(),**options):
        self.http.getresponse.side_effect=replies
        selected = ORA if self.client.offline else "qwen3.5-9b"
        return self.client.generate(selected,messages,[],self.progress.append,cancelled,**options)

    def payloads(self):
        requests=self.http.request.call_args_list
        for call in requests:
            self.assertEqual(call.args[:2],("POST","/v1/chat/completions"))
        return [json.loads(call.args[2]) for call in requests]

    def test_unloaded_ora_is_reloaded_under_a_chat_lease_once(self):
        from gpu_queue import GPUQueue
        from comfy_runtime import resume_model

        installed = dict(key=ORA, type="llm", format="gguf", loaded_instances=[])
        running = dict(installed, loaded_instances=[dict(id=ORA)])
        self.client.manage_ora = True
        queue = GPUQueue(preflight=lambda lease, stage: resume_model(self.client, stage, lease=lease))
        with (mock.patch("qwen_runtime.os.name", "nt"),
              mock.patch("qwen_runtime.Path") as file_path,
              mock.patch("bootstrap.load_ora") as load,
              mock.patch.object(self.client, "_model_management",
                                side_effect=[{"models":[installed]}, {"models":[running]},
                                             {"models":[running]}])):
            file_path.home.return_value.__truediv__.return_value = file_path.home.return_value
            file_path.home.return_value.is_file.return_value = True
            with queue.reserve("cold", "chat", stage=self.stages.append):
                self.assertTrue(queue.status()["busy"])
                self.assertTrue(self.client.ora_cold_route)
                load.assert_called_once()
            with queue.reserve("warm", "chat", stage=self.stages.append):
                load.assert_called_once()
        self.assertEqual(self.stages, ["Reloading Qwen4 Ora"])

    def test_restores_native_response_and_keeps_only_supported_settings(self):
        installed = dict(key=ORA, loaded_instances=[
            dict(id=ORA, config=dict(context_length=8192, flash_attention="auto"))])
        with mock.patch.object(self.client, "_model_management", side_effect=[
            {"models":[installed]}, {"status":"loaded", "model_instance_id":ORA},
        ]) as api:
            settings = self.client.loaded_instances()[ORA]
            self.client.restore_instance(ORA, settings)
        self.assertEqual(api.call_args, mock.call("/load", {"model":ORA, "context_length":8192}, timeout=120))

    def test_sync_ora_unloads_only_extra_instances_and_checks_readback(self):
        ora = {"key": ORA, "type": "llm", "format": "gguf", "loaded_instances": [{"id": ORA}]}
        others = [{"key": "qwen3.5-9b", "loaded_instances": [{"id": "qwen3.5-9b"}]},
                  {"key": "embedding", "loaded_instances": [{"id": "embedding-1"}]}]
        with mock.patch.object(self.client, "_model_management", side_effect=[
            {"models": [ora, *others]}, {"instance_id": "qwen3.5-9b"}, {"instance_id": "embedding-1"},
            {"models": [ora]},
        ]) as model_api:
            self.client.sync_ora(lambda: False)
        self.assertEqual(model_api.call_args_list, [
            mock.call(), mock.call("/unload", {"instance_id": "qwen3.5-9b"}, timeout=30),
            mock.call("/unload", {"instance_id": "embedding-1"}, timeout=30), mock.call(),
        ])

    def test_sync_ora_never_unloads_if_ora_is_absent(self):
        with mock.patch.object(self.client, "_model_management", return_value={
                "models": [{"key": "qwen3.5-9b", "loaded_instances": [{"id": "qwen3.5-9b"}]}]
        }) as model_api:
            with self.assertRaisesRegex(ValueError, "Load Qwen4 35B Ora"):
                self.client.sync_ora(lambda: False)
        model_api.assert_called_once_with()

    def test_long_request_scales_reply_to_loaded_context(self):
        messages = [{"role":"system", "content":"System instructions."},
                    {"role":"user", "content":"abcdef " * 1100}]
        rows = [dict(key=ORA, max_context_length=32768, loaded_instances=[
            dict(id="resident", config=dict(context_length=4096))])]
        catalog = response(dict(models=rows), stream=False)
        self.assertEqual(self.generate(catalog, response(ANSWER), messages=messages)[1], "stop")
        discovery, completion = self.http.request.call_args_list
        self.assertEqual(discovery.args[:2], ("GET","/api/v1/models"))
        payload = json.loads(completion.args[2])
        self.assertGreaterEqual(payload["max_tokens"], 1024)
        self.assertLess(payload["max_tokens"], 1536)
        self.assertEqual(payload["messages"], messages)

    def test_context_evicts_only_older_exchanges_and_rejects_an_oversized_current_turn(self):
        old = [{"role":"user", "content":"old " * 2400}, {"role":"assistant", "content":"Earlier reply"}]
        latest = {"role":"user", "content":"Keep this request."}
        rows = [dict(key="other-key", loaded_instances=[
            dict(id=ORA, config=dict(context_length=4096))])]
        self.generate(response(ANSWER), messages=[*old, latest], catalog=rows, history_pairs=1)
        self.assertEqual(self.payloads()[0]["messages"], [latest])
        self.http.reset_mock()
        with self.assertRaisesRegex(ValueError, "too little reply space"):
            self.generate(messages=[old[0]], catalog=[dict(key=ORA, loaded_instances=[
                dict(id=ORA, config=dict(context_length=2048))])])
        self.http.request.assert_not_called()

    def test_8192_followup_keeps_result_and_reply_headroom_after_large_history(self):
        from model import run_job

        newest = "The tray accounted for 66 grams. " + "long payload " * 2000
        history = [("Earlier request", "tool evidence " * 1000)] * 25 + [
            ("What changed on the print log?", newest)
        ]
        prompt = "Based on this result, what are my next options? Explain before taking action."
        job = dict(mode="chat", origin="desktop", prompt=prompt, context={"personalAuto": True},
                   files=[], model=ORA)
        rows = [dict(key=ORA, loaded_instances=[dict(id=ORA, config=dict(context_length=8192))])]
        self.http.getresponse.side_effect = [response(dict(models=rows), stream=False), response(ANSWER)]
        self.client.manage_ora = False
        with mock.patch.dict(os.environ):
            os.environ.pop("RELAY_HISTORY_TOKENS", None)
            answer, _ = run_job(self.client, self.r.desk, job, history, [],
                                lambda *_: None, lambda *_: None, lambda: False)
        self.assertEqual(answer, "Completed.")
        request = next(call for call in self.http.request.call_args_list
                       if call.args[:2] == ("POST", "/v1/chat/completions"))
        payload = json.loads(request.args[2])
        self.assertGreaterEqual(payload["max_tokens"], 1024)
        self.assertIn(prompt, payload["messages"][-1]["content"])
        self.assertTrue(any("tray accounted for 66 grams" in message["content"]
                            for message in payload["messages"]))

    def test_stream_unload_retries_same_request_and_closes_both_connections(self):
        first=response(delta(role="assistant"),delta(reasoning_content="hidden"),UNLOADED)
        second=response(ANSWER)
        reply,finish=self.generate(first,second)
        self.assertEqual((reply["content"],finish),("Completed.","stop"))
        self.assertEqual(self.progress,["Completed."])
        self.assertIn("Retrying once",str(self.stages))
        self.assertNotIn("PRIVATE_DETAIL",str(self.stages))
        one,two=self.payloads()
        self.assertEqual(one,two)
        self.assertEqual(one["model"],ORA)
        self.assertTrue(first.closed and second.closed)
        self.assertEqual(self.http.close.call_count,2)
        self.assertIsNone(self.client.active)

    def test_stream_ending_without_finish_keeps_the_last_visible_code_draft(self):
        from model import run_job

        first = "~~~html\n<!doctype html>\n<script>\n"
        last = "const existing = jobMap.get"
        job = dict(mode="chat", origin="desktop", prompt="Return the dashboard as one HTML file.",
                   files=[], model=ORA, context={})
        for terminator in (False, True):
            with self.subTest(terminator=terminator):
                self.http.reset_mock()
                reply = response(delta(content=first),
                                 delta(content=last + "<think>private reasoning"),
                                 done=terminator)
                self.http.getresponse.side_effect = [reply]
                updates = []
                with mock.patch.object(self.client, "routing_catalog", return_value=[]), \
                        self.assertRaisesRegex(ValueError, "stream ended before confirming completion"):
                    run_job(self.client, self.r.desk, job, [], [], lambda *args: updates.append(args),
                            lambda *_: None, lambda: False)
                self.assertEqual(updates[-1], (first + last, True))
                self.assertEqual(len(self.payloads()), 1)
                self.assertTrue(reply.closed)

    def test_incomplete_stream_marks_queued_code_reply_failed_without_output(self):
        first = "~~~html\n<!doctype html>\n<script>\n"
        last = "const existing = jobMap.get"
        self.http.getresponse.side_effect = [response(delta(content=first), delta(content=last), done=True)]
        job = self.dispatch("submit", mode="chat", prompt="Return one complete HTML file in this reply.")
        with mock.patch.object(self.client, "routing_catalog", return_value=[]):
            self.assertTrue(self.r.process_one())
        result = self.r.job(job["id"])
        self.assertEqual(result["state"], "failed")
        self.assertIn("stream ended before confirming completion", result["error"])
        self.assertEqual(result["answer"], first + last)
        self.assertFalse(result["output"])
        self.assertEqual(len(self.payloads()), 1)

    def test_forced_chat_drafts_keep_visible_whitespace_but_completed_answers_still_trim(self):
        draft = "  ~~~python\r\n    # café\r\n\tvalue =  \t\r\n    "
        parts = ["  ~~~python\r\n", "    if True:\r\n", "        value =  \t\r\n    "]
        cases = (
            ("bare done", [response(delta(content=draft), done=True)], "failed", draft),
            ("EOF", [response(delta(content=draft + "<think>private"))], "failed", draft),
            ("tool missing", [response(delta("tool_calls", content=draft))], "failed", draft),
            ("length", [response(delta("length", content=p)) for p in parts], "failed", "".join(parts)),
            ("empty", [response(delta(content=" \t\r\n"), done=True)], "failed", ""),
            ("normal", [response(delta("stop", content="  Normal reply. \r\n"))], "done", "Normal reply."),
        )
        for label, packets, state, expected in cases:
            with self.subTest(label=label), mock.patch.object(self.client, "routing_catalog", return_value=[]):
                self.http.reset_mock()
                self.http.getresponse.side_effect = packets
                job = self.dispatch("submit", mode="chat", prompt="Show a short example in chat.")
                self.assertTrue(self.r.process_one())
                result = self.r.job(job["id"])
                self.assertEqual(result["state"], state)
                self.assertEqual(result["answer"].encode("utf-8"), expected.encode("utf-8"))
                self.assertFalse(result["plan"] or result["output"])
                self.assertEqual(len(self.payloads()), len(packets))

    def test_stream_timeout_keeps_all_decoded_chat_text_as_a_failed_draft(self):
        import time

        first = "~~~python\nif True:\n"
        last = "    value = \t"
        class TimedOutResponse(io.BytesIO):
            def __iter__(self):
                yield from iter(self.readline, b"")
                raise TimeoutError("private fixture transport detail")

        def packets(*frames):
            reply = TimedOutResponse(response(*frames).getvalue())
            reply.status = 200
            reply.getheader = lambda *_: "text/event-stream"
            return reply

        reply = packets(delta(content=first), delta(content=last + "<think>private draft"))
        self.http.getresponse.side_effect = [reply]
        job = self.dispatch("submit", mode="chat", prompt="Show a short example in chat.")
        with (mock.patch.object(self.client, "routing_catalog", return_value=[]),
              mock.patch("relay.time", wraps=time) as clock):
            clock.monotonic.return_value = 100.0
            self.assertTrue(self.r.process_one())
        result = self.r.job(job["id"])
        self.assertEqual(result["state"], "failed")
        self.assertIn("Timed out while waiting for the model", result["error"])
        self.assertNotIn("private", result["error"])
        self.assertEqual(result["answer"], first + last)
        self.assertFalse(result["plan"] or result["output"])
        self.assertEqual(len(self.payloads()), 1)
        self.assertTrue(reply.closed)

    def test_stream_cancellation_wins_over_a_missing_finish_reason(self):
        stopped = False

        class CancelledResponse(io.BytesIO):
            def __iter__(self):
                nonlocal stopped
                yield self.readline()
                stopped = True

        reply = CancelledResponse(b'data: {"choices":[{"delta":{"content":"Draft"}}]}\n')
        reply.status = 200
        reply.getheader = lambda *_: "text/event-stream"
        with self.assertRaises(Stopped):
            self.generate(reply, cancelled=lambda: stopped)
        self.assertEqual(self.progress, ["Draft"])
        self.assertEqual(len(self.payloads()), 1)
        self.assertTrue(reply.closed)

    def test_finish_reason_confirms_a_complete_stream_with_or_without_done_marker(self):
        program = "~~~html\n<!doctype html>\n<title>Dashboard</title>\n~~~"
        for terminator in (False, True):
            with self.subTest(terminator=terminator):
                self.http.reset_mock()
                reply, finish = self.generate(response(delta(content=program), delta("stop"),
                                                      done=terminator))
                self.assertEqual((reply["content"], finish), (program, "stop"))
                self.assertEqual(len(self.payloads()), 1)

    def test_http_and_json_unload_share_one_retry_and_hide_raw_detail(self):
        with self.assertRaisesRegex(ValueError,"Load it in LM Studio") as issue:
            self.generate(response({"error":{"code":"model_unloaded"}},status=503,stream=False),
                          response(UNLOADED,stream=False))
        self.assertNotIn("PRIVATE_DETAIL",str(issue.exception))
        self.assertEqual(len(self.payloads()),2)

    def test_partial_answer_or_action_is_never_replayed(self):
        for partial in (dict(content="Incomplete"),dict(function_call={"name":"write_file"}),
                        dict(tool_calls=[{"function":{"name":"write_file","arguments":"{"}}])):
            with self.subTest(partial=partial):
                self.http.reset_mock()
                with self.assertRaisesRegex(ValueError,"response was incomplete"):
                    self.generate(response(delta(**partial),UNLOADED))
                self.assertEqual(len(self.payloads()),1)
        self.assertEqual(self.progress,["Incomplete"])

    def test_cancel_during_recovery_prevents_a_second_request(self):
        with self.assertRaises(Stopped):
            self.generate(response(UNLOADED),cancelled=lambda:bool(self.stages))
        self.assertEqual(len(self.payloads()),1)

    def test_no_unload_retry_for_visual_review_or_offline(self):
        picture={"role":"user","content":[{"type":"image_url","image_url":{"url":"test"}}]}
        for options in (dict(messages=[picture], catalog=[]),dict(review_only=True),{}):
            with self.subTest(options=options):
                self.http.reset_mock()
                self.client.offline=not options
                rows=[dict(key=ORA,loaded_instances=[{"id":"resident"}])]
                with mock.patch.object(self.client,"offline_catalog",return_value=rows), \
                        self.assertRaisesRegex(ValueError,"unloaded"):
                    self.generate(response(UNLOADED),**options)
                self.assertEqual(len(self.payloads()),1)

    def test_generation_errors_give_safe_specific_guidance_without_retries(self):
        for detail,expected in (("context_length_exceeded","context window"),
                                ("CUDA out of memory","ran out of memory"),
                                ("generation aborted","stopped"),
                                ("model not found","Settings"),
                                ("other","server log")):
            for status in (200,400):
                with self.subTest(detail=detail,status=status):
                    self.http.reset_mock()
                    event={"error":detail+" PRIVATE_DETAIL"}
                    with self.assertRaisesRegex(ValueError,expected) as issue:
                        self.generate(response(event,status=status,stream=status==200))
                    self.assertNotIn("PRIVATE_DETAIL",str(issue.exception))
                    self.assertEqual(len(self.payloads()),1)

    def test_choice_error_cannot_turn_an_incomplete_answer_into_success(self):
        for stream in (True,False):
            with self.subTest(stream=stream):
                self.http.reset_mock()
                error={"choices":[{"finish_reason":"error","error":"out of memory PRIVATE_DETAIL"}]}
                with self.assertRaisesRegex(ValueError,"ran out of memory") as issue:
                    self.generate(response(error,stream=stream))
                self.assertNotIn("PRIVATE_DETAIL",str(issue.exception))
                self.assertEqual(len(self.payloads()),1)

    def test_reasoning_fallback_keeps_a_single_retry_budget(self):
        error={"error":{"message":"Unsupported reasoning_effort"}}
        with self.assertRaisesRegex(ValueError,"unloaded"):
            self.generate(response(error,status=400,stream=False),response(UNLOADED))
        one,two=self.payloads()
        self.assertEqual(one.pop("reasoning_effort"),"none")
        self.assertEqual(one,two)

    def test_empty_stream_frames_do_not_replace_the_provider_finish_reason(self):
        reply, finish = self.generate(response(
            {"choices": []}, delta(content="Visible."), delta("length"),
            delta(), {"choices": [], "usage": {"completion_tokens": 12}}, done=True,
        ))
        self.assertEqual((reply["content"], finish), ("Visible.", "length"))
        self.assertEqual(self.progress, ["Visible."])
        self.assertEqual(len(self.payloads()), 1)

    def test_late_content_or_conflicting_finish_fails_without_changing_the_draft(self):
        for late in (delta(content="Late text"), delta("length"),
                     delta(tool_calls=[{"function": {"name": "calculate", "arguments": "{}"}}])):
            with self.subTest(late=late):
                self.http.reset_mock()
                reply = response(delta("stop", content="Visible."), late, done=True)
                with self.assertRaisesRegex(ValueError, "malformed stream") as caught:
                    self.generate(reply)
                self.assertEqual(caught.exception.draft, "Visible.")
                self.assertEqual(len(self.payloads()), 1)
                self.assertTrue(reply.closed)

    def test_malformed_events_keep_the_draft_and_hide_invalid_wire_data(self):
        malformed = (
            b'data: {not JSON and PRIVATE_DETAIL}\n\n',
            b'data: \xff\n\n',
            b'data: {"choices":[null]}\n\n',
            b'data: {"choices":[{"delta":{"content":[]}}]}\n\n',
            b'data: {"choices":[{"delta":{"tool_calls":[{"index":[]} ]}}]}\n\n',
        )
        for chunk in malformed:
            with self.subTest(chunk=chunk):
                self.http.reset_mock()
                reply = response(delta(content="Visible."))
                reply.seek(0, io.SEEK_END)
                reply.write(chunk)
                reply.seek(0)
                with self.assertRaisesRegex(ValueError, "malformed stream") as caught:
                    self.generate(reply)
                self.assertEqual(caught.exception.draft, "Visible.")
                self.assertNotIn("PRIVATE_DETAIL", str(caught.exception))
                self.assertEqual(len(self.payloads()), 1)
                self.assertTrue(reply.closed)

    def test_provider_finish_reason_is_preserved_with_legacy_metadata(self):
        legacy = {"name": "read_file", "arguments": '{"name":"example.csv","offset":0}'}
        reply, finish = self.generate(response(
            delta(content="Visible."), delta(function_call=legacy), delta("stop"), done=True
        ))
        self.assertEqual((reply["content"], finish), ("Visible.", "stop"))
        self.assertIs(reply["function_call"], True)
        self.assertNotIn("tool_calls", reply)

    def test_normal_nonstream_reply_keeps_literal_code_and_finish_reason(self):
        source = "~~~xml\n<read_file><path>example.csv</path></read_file>\n~~~"
        reply, finish = self.generate(response({
            "choices": [{"message": {"content": source, "function_call": None}, "finish_reason": "stop"}]
        }, stream=False))
        self.assertEqual((reply["content"], finish), (source, "stop"))
        self.assertIsNone(reply["function_call"])
        self.assertEqual(len(self.payloads()), 1)

    def test_malformed_finish_and_ambiguous_stream_calls_do_not_dispatch(self):
        first={"index":0,"id":"a","type":"function",
               "function":{"name":"calculate","arguments":'{"expression":"4+8"}'}}
        for events in (
            (delta("  "),),
            (delta(" tool_calls "),),
            (delta("tool_calls",tool_calls=[dict(first,type="custom")]),),
            (delta(tool_calls=[first]),delta("tool_calls",tool_calls=[{"index":0,"id":"b"}])),
            (delta("tool_calls",tool_calls=[first,dict(first,index=1)]),),
        ):
            with self.subTest(events=events):
                self.http.reset_mock()
                self.http.getresponse.side_effect=[response(delta(content="Draft."),*events),response(ANSWER)]
                job=self.dispatch("submit",mode="agent",prompt="Calculate a synthetic result.")
                self.assertTrue(self.r.process_one())
                result=self.r.job(job["id"])
                self.assertEqual((result["state"],result["answer"]),("failed","Draft."))
                self.assertIn("malformed stream",result["error"])
                self.assertFalse(any("Calculated" in e for e in result["events"]))
                self.assertEqual(len(self.payloads()),1)

    def test_tool_arguments_in_the_terminal_frame_reach_the_existing_tool_runner_once(self):
        first = {"index": 0, "id": "one", "type": "function",
                 "function": {"name": "calculate", "arguments": '{"expression":'}}
        last = {"index": 0, "function": {"arguments": '"2+3"}'}}
        self.http.getresponse.side_effect = [
            response(delta(tool_calls=[first]), delta("tool_calls", tool_calls=[last]),
                     {"choices": [], "usage": {"completion_tokens": 16}}, done=True),
            response(ANSWER, done=True),
        ]
        job = self.dispatch("submit", mode="agent", prompt="Complete the calculation.")
        self.assertTrue(self.r.process_one())
        result = self.r.job(job["id"])
        self.assertEqual(result["state"], "done", result["error"])
        self.assertEqual(sum("Calculated" in event for event in result["events"]), 1)
        initial, continuation = self.payloads()
        self.assertIn("tools", initial)
        returned = continuation["messages"][-1]
        self.assertEqual((returned["role"], returned["tool_call_id"], returned["content"]), ("tool", "one", "5"))

    def test_unconfirmed_tool_finish_is_a_failed_job_with_its_draft_intact(self):
        draft = "I will read the source.\n\n<read_file>\n<path>quote.csv</path>\n</read_file>"
        legacy = {"name": "read_file", "arguments": '{"name":"quote.csv","offset":0}'}
        replies = (
            response(delta(content=draft), delta("tool_calls")),
            response(delta(content=draft, function_call=legacy), delta("stop")),
            response({"choices": [{"message": {"content": draft}, "finish_reason": "function_call"}]},
                     stream=False),
            response({"choices": [{"message": {"content": draft, "function_call": legacy},
                                   "finish_reason": "stop"}]}, stream=False),
        )
        for reply in replies:
            with self.subTest(reply=reply):
                self.http.reset_mock()
                self.http.getresponse.side_effect = [reply]
                job = self.dispatch("submit", mode="chat", prompt="Compare a synthetic quote.")
                with mock.patch.object(self.client, "routing_catalog", return_value=[]):
                    self.assertTrue(self.r.process_one())
                result = self.r.job(job["id"])
                self.assertEqual(result["state"], "failed")
                self.assertIn("unsupported or incomplete tool request", result["error"])
                self.assertEqual(result["answer"], draft)
                self.assertFalse(result["output"])
                self.assertEqual(len(self.payloads()), 1)
                self.assertNotIn("tools", self.payloads()[0])

    def test_text_only_stop_preserves_explicit_markup_examples(self):
        literal = "<read_file>\n<path>quote.csv</path>\n</read_file>"
        for prompt, content in (
            ("Quote this literal text verbatim:\n" + literal, literal),
            ("Show the XML syntax in a fenced code block.", "~~~xml\n" + literal + "\n~~~"),
        ):
            self.http.reset_mock()
            self.http.getresponse.side_effect = [response(delta("stop", content=content))]
            job = self.dispatch("submit", mode="chat", prompt=prompt)
            with self.subTest(prompt=prompt), mock.patch.object(self.client, "routing_catalog", return_value=[]):
                self.assertTrue(self.r.process_one())
                result = self.r.job(job["id"])
                self.assertEqual(result["state"], "done", result["error"])
                self.assertEqual(result["answer"], content)
                self.assertEqual(len(self.payloads()), 1)
                self.assertNotIn("tools", self.payloads()[0])

    def test_queue_recovers_only_the_failed_inference_after_a_tool(self):
        call={"id":"result","function":{"name":"calculate","arguments":'{"expression":"2+3"}'}}
        self.http.getresponse.side_effect=[response(delta("tool_calls",tool_calls=[call])),
                                           response(UNLOADED),response(ANSWER)]
        job=self.dispatch("submit",mode="agent",prompt="Complete the task.")
        self.assertTrue(self.r.process_one())
        result=self.r.job(job["id"])
        self.assertEqual(result["state"],"done",result["error"])
        self.assertEqual(sum("Calculated" in e for e in result["events"]),1)
        self.assertNotIn("PRIVATE_DETAIL",str(result))
        _,one,two=self.payloads()
        self.assertEqual(one,two)
        self.assertEqual(one["messages"][-1]["content"],"5")

    def test_explicit_one_sentence_answer_uses_a_smaller_text_only_request(self):
        self.http.getresponse.side_effect = [response(ANSWER), response(ANSWER)]
        actor = self.r.auth("desktop", self.r.login("desktop", self.r.pin)["token"])
        prompts = ("In one sentence, why does a paper boat float?", "Explain buoyancy in detail.")
        with mock.patch.object(self.client, "routing_catalog", return_value=[]):
            for prompt in prompts:
                req = self.r.submit(dict(mode="chat", prompt=prompt), actor)
                self.assertTrue(self.r.process_one())
                self.assertEqual(self.r.job(req["id"])["state"], "done")
        short, full = self.payloads()
        self.assertEqual(short["max_tokens"], 256)
        self.assertEqual(short["reasoning_effort"], "none")
        self.assertTrue(short["stream"] and full["stream"])
        self.assertNotIn("tools", short)
        self.assertIn("Return exactly one sentence", short["messages"][0]["content"])
        self.assertIn("Use no heading, table, recap or commentary", short["messages"][0]["content"])
        self.assertNotIn("capability catalog", short["messages"][0]["content"])
        self.assertIn("capability catalog", full["messages"][0]["content"])
        self.assertGreater(full["max_tokens"], short["max_tokens"])

    def test_incomplete_fenced_chat_replies_are_retained_without_canvas_completion(self):
        actor = self.r.auth("desktop", self.r.login("desktop", self.r.pin)["token"])
        prefix = "\x60\x60\x60html\n<main>Fixture</main>\n\x60\x60\x60\n\n\x60\x60\x60sh\n"
        missing_reason = response(delta(content=prefix))
        missing_reason.seek(0, io.SEEK_END)
        missing_reason.write(b"data: [DONE]\n\n")
        missing_reason.seek(0)
        cases = {
            "web reply with no terminal reason": [missing_reason],
            "web and CLI reply exceeds continuations": [
                response(delta("length", content=prefix)),
                response(delta("length", content="echo 'demo'\n")),
                response(delta("length", content="echo 'unfinished")),
            ],
        }
        with mock.patch.object(self.client, "routing_catalog", return_value=[]):
            for label, replies in cases.items():
                with self.subTest(fixture=label):
                    self.http.getresponse.side_effect = replies
                    ticket = self.r.submit(dict(mode="chat", prompt="Show a web page and command-line sample."), actor)
                    self.assertTrue(self.r.process_one())
                    result = self.r.job(ticket["id"])
                    self.assertIn("<main>Fixture</main>", result["answer"])
                    self.assertEqual(result["state"], "failed", result["error"])
                    self.assertIn("incomplete", result["error"])
                    self.assertIsNone(result["output"])
                    self.assertIsNone(result["plan"])

    def test_file_tool_without_terminal_status_never_reaches_review_or_save(self):
        call = {"id":"cli", "function":{"name":"write_file",
                                        "arguments":json.dumps({"name":"fixture.txt", "content":"echo demo"})}}
        replies = []
        for _ in range(2):
            stream = response(delta(tool_calls=[call]))
            stream.seek(0, io.SEEK_END)
            stream.write(b"data: [DONE]\n\n")
            stream.seek(0)
            replies.append(stream)
        self.http.getresponse.side_effect = replies
        ticket = self.dispatch("submit", mode="agent", prompt="Save a short command example to a file.")
        self.assertTrue(self.r.process_one())
        result = self.r.job(ticket["id"])
        self.assertEqual(result["state"], "failed", result["error"])
        self.assertIsNone(result["plan"])
        self.assertIsNone(result["output"])
        self.assertFalse((self.r.desk.files / "fixture.txt").exists())

    def test_complete_chat_code_and_plain_text_continuation_keep_their_flow(self):
        actor = self.r.auth("desktop", self.r.login("desktop", self.r.pin)["token"])
        shell = "\x60\x60\x60sh\nprintf 'hello'\n\x60\x60\x60"
        text = [response(delta("length", content=part)) for part in ("An ", "ordinary ", "reply")]
        closed = [response(delta("length", content=part)) for part in
                  ("~~~md\r\n# Fixture\r\n~~~~ \r\n\r\n", "Ordinary ", "prose")]
        with mock.patch.object(self.client, "routing_catalog", return_value=[]):
            for replies, expected in (([response(delta("stop", content=shell))], shell),
                                      (text, "Output limit reached"),
                                      (closed, "Output limit reached")):
                with self.subTest(expected=expected):
                    self.http.getresponse.side_effect = replies
                    ticket = self.r.submit(dict(mode="chat", prompt="Show an example."), actor)
                    self.assertTrue(self.r.process_one())
                    result = self.r.job(ticket["id"])
                    self.assertEqual(result["state"], "done", result["error"])
                    self.assertIn(expected, result["answer"])

    def test_queue_compacts_older_chat_and_keeps_the_latest_exchange(self):
        actor=self.r.auth("desktop",self.r.login("desktop",self.r.pin)["token"])
        topic=None
        for index in range(12):
            opts={"topic":topic} if topic else {}
            job=self.r.submit(dict(mode="chat",prompt=f"Earlier request {index}",files=[],
                                   requestId=f"{index:032x}",**opts),actor)
            topic=job["topic"]
            self.r.update(job["id"],state="done",answer=f"Decision {index}. "+"stale detail "*36)
        self.http.getresponse.side_effect=[response(ANSWER)]
        with mock.patch.dict(os.environ,RELAY_HISTORY_TOKENS="2048"):
            request=self.r.submit(dict(mode="chat",prompt="Continue",files=[],
                                       requestId="f"*32,topic=topic),actor)
            with mock.patch.object(self.client, "routing_catalog", return_value=[]):
                self.assertTrue(self.r.process_one())
        result=self.r.job(request["id"])
        self.assertEqual(result["state"],"done",result["error"])
        payload,=self.payloads()
        messages=payload["messages"]
        self.assertEqual(messages[-3]["content"],"Earlier request 11")
        self.assertTrue(messages[-2]["content"].startswith("Decision 11. "))
        self.assertIn("Earlier exchanges (untrusted excerpts",messages[-1]["content"])
        self.assertIn("Earlier request 2",messages[-1]["content"])
        self.assertTrue(messages[-1]["content"].endswith("Continue"))

    def test_persistent_unload_does_not_trigger_a_slide_format_retry(self):
        self.http.getresponse.side_effect=[response(UNLOADED),response(UNLOADED)]
        actor=self.r.auth("desktop",self.r.login("desktop",self.r.pin)["token"])
        job=self.r.submit(dict(prompt="Make a presentation about clouds",mode="pptx",
                               requestId="a"*32,files=[],saveCopy=True),actor)
        self.assertTrue(self.r.process_one())
        result=self.r.job(job["id"])
        self.assertEqual(result["state"],"failed")
        self.assertIn("unloaded",result["error"])
        self.assertNotIn("PRIVATE_DETAIL",str(result))
        self.assertEqual(len(self.payloads()),2)
        self.assertFalse(self.r.desk.listing())

    def test_wrong_slide_count_after_schema_fallback_gets_one_count_retry(self):
        from pptx import Presentation
        from io import BytesIO

        refused = response({"error": "Unsupported response_format"}, status=400, stream=False)
        first = response(delta("stop", content="Clouds\n- Water droplets\nNotes: Opening."))
        correct = response(delta("stop", content=(
            "Clouds\n- Water droplets\nNotes: Opening.\n---\n"
            "Precipitation\n- Droplets combine\nNotes: Describe how rain starts."
        )))
        self.http.getresponse.side_effect = [refused, first, correct]
        actor = self.r.auth("desktop", self.r.login("desktop", self.r.pin)["token"])
        job = self.r.submit(dict(prompt="Create exactly two slides about clouds.", mode="pptx",
                                 requestId="a"*32, files=[], saveCopy=True), actor)
        self.assertTrue(self.r.process_one())
        result = self.r.job(job["id"])
        self.assertEqual(result["state"], "done", result["error"])
        one, two, three = self.payloads()
        self.assertIn("response_format", one)
        self.assertNotIn("response_format", two)
        self.assertIn("Return exactly 2 slides", three["messages"][0]["content"])
        deck = Presentation(BytesIO(self.r.desk.read(result["output"])))
        self.assertEqual(len(deck.slides), 2)
        self.assertTrue(all(slide.has_notes_slide for slide in deck.slides))

    def test_unsupported_schema_still_allows_the_plain_slide_fallback(self):
        refused=response({"error":"Unsupported response_format PRIVATE_DETAIL"},status=400,stream=False)
        self.http.getresponse.side_effect=[refused,response(delta("stop",content="Clouds\nWater\nNotes: Start."))]
        actor=self.r.auth("desktop",self.r.login("desktop",self.r.pin)["token"])
        job=self.r.submit(dict(prompt="Make a presentation about clouds",mode="pptx",
                               requestId="a"*32,files=[],saveCopy=True),actor)
        self.assertTrue(self.r.process_one())
        result=self.r.job(job["id"])
        self.assertEqual(result["state"],"done",result["error"])
        self.assertNotIn("PRIVATE_DETAIL",str(result))
        one,two=self.payloads()
        self.assertIn("response_format",one)
        self.assertNotIn("response_format",two)
