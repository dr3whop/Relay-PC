"""Deterministic Chat timing checks. No listener, provider or GPU."""
import json
import logging
from unittest import TestCase, mock

import chat_timing
import model
from tests import test_relay


def event(value):
    return b"data: " + json.dumps(value).encode() + b"\n"


class TimingTests(TestCase):
    def reading(self, frames, tick, trace, *, content_type="text/event-stream", document=None):
        studio = model.Studio()
        response = mock.Mock()
        response.getheader.return_value = content_type
        response.read.return_value = json.dumps(document).encode()
        response.__iter__ = lambda _: iter(frames())
        connection = mock.Mock()
        with mock.patch.object(studio,"http",return_value=(connection,response)) as http, trace.bind():
            result = studio._completion({"max_tokens": 3072}, lambda _: tick(7), lambda: False, False)
            self.assertEqual(http.call_args.args[1], {"max_tokens":3072})
        connection.close.assert_called_once_with()
        return result

    def test_stream_reasoning_visible_and_reported_usage_are_distinct(self):
        clock = [0]
        def tick(ms):
            clock[0] += ms * 1_000_000
        with mock.patch.object(chat_timing,"perf_counter_ns",side_effect=lambda:clock[0]):
            trace = chat_timing.ChatTiming(.25)
            def frames():
                tick(4)
                yield event({"choices":[{"delta":{"role":"assistant"}}]})
                tick(6)
                yield event({"choices":[{"delta":{"reasoning_content":"PRIVATE_REASONING"}}]})
                tick(20)
                yield event({"choices":[{"delta":{"content":"PRIVATE_REPLY"}}]})
                trace.published()
                tick(1)
                yield event({"choices":[{"finish_reason":"stop"}]})
                yield event({"usage":{"prompt_tokens":41,"completion_tokens":12,
                                      "total_tokens":"invalid","other":"PRIVATE_USAGE"}})
            reply, reason = self.reading(frames,tick,trace)
            self.assertEqual((reply["content"],reason),("PRIVATE_REPLY","stop"))
            with self.assertLogs(chat_timing.LOG,level=logging.DEBUG) as logs:
                trace.finish("done")
        self.assertNotIn("PRIVATE",logs.output[0])
        self.assertEqual(trace.row["queue_wait_ms"],250.0)
        self.assertEqual(trace.row["first_server_visible_ms"],37.0)
        self.assertEqual(trace.row["completions"],[dict(requested_max_tokens=3072,elapsed_ms=38.0,
            first_provider_delta_ms=10.0,finish_reason="stop",
            usage={"prompt_tokens":41,"completion_tokens":12},outcome="returned")])

    def test_no_stream_delta_or_tokens_are_invented_and_failed_requests_are_kept(self):
        trace = chat_timing.ChatTiming(-1)
        def broken():
            yield b"data: broken\n"
        with self.assertRaises(model._IncompleteStream):
            self.reading(broken,lambda _:None,trace)
        result = self.reading(lambda:(),lambda _:None,trace,content_type="application/json",document={
            "choices":[{"message":{"content":"PRIVATE_REPLY"},"finish_reason":"stop"}]})
        self.assertEqual(result[1],"stop")
        self.assertIsNone(trace.row["queue_wait_ms"])
        self.assertEqual(trace.row["completion_count"],2)
        bad, full = trace.row["completions"]
        self.assertEqual((bad["outcome"],bad["finish_reason"]),("raised",None))
        self.assertIsNone(full["usage"])
        self.assertIsNone(full["first_provider_delta_ms"])
        self.assertIsNone(chat_timing.current())


class ChatJobTimingTests(TestCase):
    setUp = test_relay.ChatCodingPromptTests.setUp
    reply_rules = test_relay.ChatCodingPromptTests.reply_rules

    def test_opt_in_actual_job_records_grounding_and_completion_state_without_content(self):
        with self.assertLogs(chat_timing.LOG,level=logging.DEBUG) as logs:
            self.reply_rules("Tell me a plain PRIVATE_PROMPT fact.",answer="PRIVATE_ANSWER")
        self.assertEqual(len(logs.output),1)
        self.assertNotIn("PRIVATE",logs.output[0])
        record=json.loads(logs.output[0].split("chat timing ",1)[1])
        self.assertGreaterEqual(record["queue_wait_ms"],0)
        self.assertGreaterEqual(record["grounding_ms"],0)
        self.assertGreaterEqual(record["first_server_visible_ms"],0)
        self.assertEqual(record["final_state"],"done")
        self.assertEqual(record["completion_count"],0)

    def test_disabled_logger_emits_no_record(self):
        with mock.patch.object(chat_timing.LOG,"isEnabledFor",return_value=False), \
             mock.patch.object(chat_timing.LOG,"debug") as logger:
            self.reply_rules("Tell me a plain fact.",answer="A synthetic reply.")
        logger.assert_not_called()
        self.assertIsNone(chat_timing.current())


    def test_cancelled_job_records_terminal_state_without_recording_the_draft(self):
        job=self.relay.dispatch("submit",dict(prompt="Tell me a PRIVATE_PROMPT fact.",mode="chat"),
                                "desktop",self.actor)

        def stop():
            self.relay.dispatch("action",dict(action="cancel",id=job["id"]),"desktop",self.actor)
            return "PRIVATE_DRAFT"

        self.studio.steps=[stop]
        with self.assertLogs(chat_timing.LOG,level=logging.DEBUG) as logs:
            self.assertTrue(self.relay.process_one())
        record=json.loads(logs.output[0].split("chat timing ",1)[1])
        self.assertEqual(record["final_state"],"cancelled")
        self.assertIsNone(record["first_server_visible_ms"])
        self.assertNotIn("PRIVATE",logs.output[0])
        self.assertIsNone(chat_timing.current())
