"""Temporary Chat with in-memory sessions and scripted local model responses."""
import asyncio
import io
import json
from threading import Event
from unittest import TestCase, mock

from gpu_queue import GPUQueue
from model import ORA, Studio
import project_spaces as spaces
import temporary_chat as temporary
from tests.test_project_spaces import Core


class TemporaryChatTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict("os.environ", RELAY_OFFLINE="", LM_API_TOKEN="fixture"))
        self.enterContext(mock.patch("model.HTTPConnection", side_effect=AssertionError("No network")))
        self.core = c = Core()
        self.addCleanup(c.db.close)
        spaces.migrate(c.db)
        c.offline, c.studio, c.gpu, c.stopping = False, Studio(), GPUQueue(), Event()
        c.studio.interrupt = mock.Mock()
        c.pref = mock.Mock(return_value="chat-model")
        self.pc = {"id":"one"}
        self.request = dict(project="owner", version=0, prompt="What comes next?", turns=[])
        self.offline_model = dict(key="chat-model", type="llm", format="gguf",
                                  loaded_instances=[dict(id="chat-instance")])
        self.rows = [dict(key=ORA, type="llm", format="gguf", loaded_instances=[dict(id=ORA)]),
                     self.offline_model]
        self.calls = []
        self.message = dict(role="assistant", content="<think>PRIVATE</think>Next step.", reasoning_content="PRIVATE")
        self.finish = "stop"
        self.http = self.enterContext(mock.patch.object(Studio, "http", side_effect=self.transport))

    def transport(self, route, payload=None, **kwargs):
        if route == "/api/v1/models":
            body = dict(models=self.rows)
        elif route == "/v1/chat/completions":
            self.calls.append(payload)
            body = dict(choices=[dict(message=self.message, finish_reason=self.finish)])
        else:
            raise AssertionError(route)
        response = io.BytesIO(json.dumps(body).encode())
        response.getheader = lambda *_: "application/json"
        return mock.Mock(), response

    def ask(self, *, session=None, disconnect=None, **changes):
        async def receive():
            if disconnect is None:
                await asyncio.Future()
            await asyncio.to_thread(disconnect.wait, 3)
            return {"type":"http.disconnect"}
        return asyncio.run(temporary.respond(self.core, self.pc if session is None else session,
                                            mock.Mock(receive=receive), {**self.request, **changes}))

    def test_browser_supplies_only_history_and_no_server_state_remains(self):
        first = "First prompt, 日本語."
        turns = [dict(prompt=first, answer="First answer."), dict(prompt="Second", answer="Second answer.")]
        queries = []
        self.core.db.set_trace_callback(queries.append)
        before = self.core.db.total_changes
        result = self.ask(turns=turns)
        self.assertEqual(set(result), {"project", "version", "answer", "model", "elapsedMs"})
        self.assertEqual((result["project"], result["version"]), ("owner", 0))
        self.assertEqual(result["answer"], "Next step.")
        self.assertEqual(result["model"], ORA)
        self.assertGreaterEqual(result["elapsedMs"], 0)
        payload, = self.calls
        self.assertEqual(payload["model"], ORA)
        self.assertEqual(payload["max_tokens"], 1536)
        self.assertNotIn("tools", payload)
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual([m["role"] for m in payload["messages"]],
                         ["system", "user", "assistant", "user", "assistant", "user"])
        self.assertEqual([m["content"] for m in payload["messages"][1:]],
                         [first, "First answer.", "Second", "Second answer.", self.request["prompt"]])
        self.ask(prompt="An unrelated temporary conversation")
        self.assertEqual(len(self.calls[1]["messages"]), 2)
        self.assertNotIn("First prompt", str(self.calls[1]))
        self.assertEqual(self.core.db.total_changes, before)
        self.assertTrue(all(q.startswith("SELECT ") and "notes" not in q and "First prompt" not in q
                            for q in queries))
        self.assertEqual(set(c.args for c in self.core.pref.call_args_list), {("model",)})
        self.assertFalse(self.core.gpu.status()["busy"])

    def test_only_bounded_plain_text_pairs_can_be_sent(self):
        pair = {"prompt":"p", "answer":"a"}
        invalid = [dict(prompt=x) for x in (None, "  ", "a"*4001, "\ud800", "a\x00b", ["tool"])]
        invalid.extend(dict(turns=x) for x in (None, {}, "prior", [pair]*9, [None], [["a","b"]],
                       [dict(pair, role="system")], [dict(pair, answer="a"*6001)],
                       [dict(pair, prompt="")], [dict(pair, answer={"image_url":"fake"})],
                       [dict(pair, answer="a"*6000)]*3))
        invalid.extend({key:"private"} for key in ("model", "mode", "files", "tools", "draft",
                                                    "actor", "topic", "replyStyle", "notes", "links"))
        for options in invalid:
            with self.subTest(fields=list(options)), self.assertRaises(ValueError):
                self.ask(**options)
        self.http.assert_not_called()
        self.ask(turns=[dict(prompt="x"*2000, answer="y"*4000)]*2, prompt="z"*4000)
        self.assertEqual(len(self.calls), 1)

    def test_unauthorized_expired_paired_or_stale_project_rejected_before_inference(self):
        for fields in (dict(session={}), dict(session={"id":"mobile"}), dict(project="legacy"),
                       dict(project="paired-mobile"), dict(version=False), dict(version=1)):
            with self.assertRaises(ValueError):
                self.ask(**fields)
        created = spaces.dispatch(self.core, self.pc, dict(op="create", version=0, name="School"))
        with self.assertRaises(ValueError):
            self.ask()
        with self.assertRaises(ValueError):
            self.ask(session={"id":"two"}, project=created["project"], version=1)
        self.core.sql("UPDATE sessions SET expires=0 WHERE id='one'")
        with self.assertRaises(ValueError):
            self.ask(project=created["project"], version=1)
        self.http.assert_not_called()

    def test_project_switch_back_does_not_restore_stale_access(self):
        for route in ("/api/v1/models", "/v1/chat/completions"):
            def change(path, *args, **kwargs):
                if path == route:
                    start = self.request["version"]
                    spaces.dispatch(self.core, self.pc, dict(op="create", version=start, name="Work "+str(start)))
                    spaces.dispatch(self.core, self.pc, dict(op="select", version=start+1, project="owner"))
                return self.transport(path, *args, **kwargs)
            self.http.side_effect = change
            with self.assertRaisesRegex(ValueError, "project changed"):
                self.ask()
            self.request["version"] += 2
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.core.gpu.status()["busy"])

    def test_project_with_memory_disabled_still_gets_an_isolated_turn(self):
        state = spaces.dispatch(self.core, self.pc, dict(op="create", name="Maker", version=0))
        spaces.dispatch(self.core, self.pc, dict(op="memory", version=1, enabled=False, memoryRevision=0))
        spaces.change_note(self.core, self.pc, state["project"], 1, "memory", {"value":"Secret note"})
        before = self.core.db.total_changes
        result = self.ask(project=state["project"], version=1)
        self.assertEqual((result["project"], result["version"]), (state["project"], 1))
        self.assertNotIn("Secret note", str(self.calls))
        self.assertEqual(self.core.db.total_changes, before)

    def test_unloaded_missing_or_changed_selection_cannot_supply_an_answer(self):
        self.core.pref.return_value = ""
        with self.assertRaisesRegex(ValueError, "Select the Chat model"):
            self.ask()
        self.http.assert_not_called()
        inventory = self.rows
        self.rows = [self.offline_model]
        self.core.pref.return_value = "chat-model"
        with self.assertRaisesRegex(ValueError, "Qwen4 Ora"):
            self.ask()
        self.assertFalse(self.calls)
        self.rows = inventory
        self.core.pref.side_effect = ["chat-model", "chat-model", "alternate"]
        with self.assertRaisesRegex(ValueError, "model changed"):
            self.ask()
        self.assertEqual(len(self.calls), 1)

    def test_offline_allowlist_and_pinned_private_client_never_fall_back_to_other_transport(self):
        self.core.offline = True
        with mock.patch.dict("os.environ", RELAY_OFFLINE_MODELS='["other"]'), self.assertRaises(ValueError):
            self.ask()
        self.assertFalse(self.calls)
        with mock.patch.dict("os.environ", RELAY_OFFLINE_MODELS='["chat-model"]'):
            self.assertEqual(self.ask()["model"], "chat-instance")
        self.http.reset_mock()
        private = Studio()
        private.offline = True
        private.offline_catalog = mock.Mock(return_value=self.rows)
        private.http = mock.Mock(side_effect=self.transport)
        self.core.studio.review_client = mock.Mock(return_value=private)
        self.assertEqual(self.ask()["answer"], "Next step.")
        private.http.assert_called_once()
        for unavailable in (self.core.studio, Studio()):
            self.core.studio.review_client.return_value = unavailable
            with self.assertRaises(ValueError):
                self.ask()
        self.http.assert_not_called()

    def test_partial_tool_malformed_and_provider_error_responses_are_discarded(self):
        for text in (None, [], "", "<analysis>private", "<think>private", "\udc00", "x"*6001):
            self.message["content"] = text
            with self.assertRaisesRegex(ValueError, "complete text answer"):
                self.ask()
        self.message = dict(role="assistant", content="ignored", tool_calls=[{"name":"create_file"}])
        with self.assertRaises(ValueError):
            self.ask()
        self.message.pop("tool_calls")
        self.finish = "length"
        with self.assertRaises(ValueError):
            self.ask()
        with mock.patch.object(Studio, "generate", side_effect=ValueError("PRIVATE REQUEST")):
            with self.assertRaises(ValueError) as error:
                self.ask()
        self.assertNotIn("PRIVATE", str(error.exception))
        self.assertFalse(self.core.gpu.status()["busy"])

    def test_busy_and_paused_gpu_do_not_start_or_interrupt_anything(self):
        with self.core.gpu.reserve("job", "vision"):
            with self.assertRaises(ValueError):
                self.ask()
            self.assertEqual(self.core.gpu.status()["kind"], "vision")
        self.core.gpu.set_paused(True)
        with self.assertRaises(ValueError):
            self.ask()
        self.http.assert_not_called()
        self.core.studio.interrupt.assert_not_called()

    def test_disconnect_timeout_and_shutdown_interrupt_only_the_private_request(self):
        for why in ("disconnect", "timeout", "shutdown"):
            started, released = Event(), Event()
            def hold(*args):
                if why == "shutdown":
                    self.core.stopping.set()
                started.set()
                released.wait(3)
                return self.message, "stop"
            with self.subTest(why=why), mock.patch.object(Studio, "generate", side_effect=hold), \
                    mock.patch.object(Studio, "interrupt", side_effect=released.set), \
                    mock.patch.object(temporary, "TIMEOUT", .2 if why == "timeout" else 3):
                with self.assertRaises(ValueError):
                    self.ask(disconnect=started if why == "disconnect" else None)
                self.assertTrue(started.is_set() and released.is_set())
                self.core.studio.interrupt.assert_not_called()
                with self.core.gpu.reserve("next", "chat", timeout=2):
                    self.assertEqual(self.core.gpu.status()["kind"], "chat")
