"""Real queue and LM Studio client with an in-memory loopback transport."""
import io
import json
import tempfile
from unittest import TestCase, mock

from model import Studio, Stopped
import model_handoff as handoff
from relay import Relay


def entry(name,size,loaded=False,tools=True):
    return dict(key=name,type="llm",format="gguf",size_bytes=size,max_context_length=32768,
                capabilities=dict(reasoning={"allowed_options":["on"]},trained_for_tool_use=tools),
                loaded_instances=[dict(id=name+"-loaded")] if loaded else [])


class ModelHandoffTests(TestCase):
    def setUp(self):
        folder=self.enterContext(tempfile.TemporaryDirectory())
        self.core=Relay(folder,Studio())
        self.addCleanup(self.core.close)
        self.auth=self.core.auth("desktop",self.core.login("desktop",self.core.pin)["token"])
        self.core.persist("model","chat")
        self.catalog=[entry("chat",9,True),entry("larger",35),entry("specific",13)]
        self.http=self.enterContext(mock.patch.object(self.core.studio,"http",side_effect=self.request))
        self.available=self.enterContext(mock.patch.object(handoff,"_available",return_value=64))
        self.idle=self.enterContext(mock.patch("comfy_runtime.release_idle",return_value=False))
        self.calls=[]
        self.fail_load=False

    def request(self,route,payload=None,**kwargs):
        self.calls.append((route,payload))
        if route=="/api/v1/models":
            result=dict(models=self.catalog)
        elif route=="/api/v1/models/load":
            if self.fail_load:
                raise ValueError("Unavailable")
            result=dict(instance_id=payload["model"]+"-new")
        elif route=="/v1/chat/completions":
            result=dict(choices=[dict(message=dict(role="assistant",content="A concise result."),finish_reason="stop")])
        elif route=="/api/v1/models/unload":
            result=dict(success=True)
        else:
            raise AssertionError(route)
        stream=io.BytesIO(json.dumps(result).encode())
        stream.getheader=lambda *a:"application/json"
        return mock.Mock(),stream

    def queue(self,prompt="Compare and contrast the two designs.",**extra):
        return self.core.dispatch("submit",dict(prompt=prompt,mode="chat",autoRoute=True,**extra),
                                  "desktop",self.auth)["id"]

    def finish(self,jid):
        self.core.process_one()
        row=self.core.job(jid)
        self.assertEqual(row["state"],"done",row["error"])
        return row

    def test_simple_request_keeps_chat_complex_one_loads_runs_and_releases_just_its_instance(self):
        self.assertEqual(self.finish(self.queue("What is the capital of Spain?"))["model"],"chat")
        self.assertEqual([r for r,_ in self.calls],["/v1/chat/completions"])
        result=self.finish(self.queue())
        self.assertEqual(result["model"],"larger-new")
        self.assertIn("Handed off",str(result["events"]))
        self.assertEqual(self.calls[-3],("/api/v1/models/load",dict(model="larger",context_length=16384)))
        self.assertEqual(self.calls[-2][1]["model"],"larger-new")
        self.assertEqual(self.calls[-1],("/api/v1/models/unload",dict(instance_id="larger-new")))
        self.assertEqual(self.core.pref("model"),"chat")
        self.idle.assert_not_called()

    def test_snapshot_beats_later_changes_and_already_loaded_instance_is_never_unloaded(self):
        self.core.persist("reasoning_model","specific")
        self.catalog[-1]=entry("specific",13,True)
        task=self.queue("Use the reasoning model for this question.")
        self.core.persist("reasoning_model","larger")
        self.assertEqual(self.finish(task)["model"],"specific-loaded")
        self.assertEqual([r for r,_ in self.calls],["/api/v1/models","/v1/chat/completions"])

    def test_pressure_and_failed_load_return_to_queued_model_without_double_generation(self):
        self.available.return_value=2
        self.assertEqual(self.finish(self.queue())["model"],"chat")
        self.idle.assert_called_once_with()
        self.assertNotIn("/api/v1/models/load",[r for r,_ in self.calls])
        self.fail_load=True
        self.available.return_value=64
        result=self.finish(self.queue())
        self.assertEqual(result["model"],"chat")
        self.assertIn("Continuing with",str(result["events"]))
        self.assertEqual([r for r,_ in self.calls].count("/v1/chat/completions"),2)
        self.assertNotIn("/api/v1/models/unload",[r for r,_ in self.calls])

    def test_no_remote_or_untrained_tool_candidate_and_no_arbitrary_model_from_prompt(self):
        items=[entry("chat",9),entry("other",50,tools=False),dict(entry("network",100),format="remote")]
        self.assertIsNone(handoff._choose(items,"chat","",True))
        self.assertIsNone(handoff._choose(items,"chat","network",False))
        self.assertIsNone(handoff._choose(items,"chat","unknown",False))
        self.assertFalse(handoff.reason("Make a complex video","comfy"))
        self.assertFalse(handoff.reason("Open Firefox and compare two products","desktop"))

    def test_stopped_after_load_releases_new_instance_and_never_runs_the_prompt(self):
        job=self.core.job(self.queue())
        def cancelled():
            return any(r.endswith("/load") for r,_ in self.calls)
        with self.assertRaises(Stopped), handoff.borrow(self.core.studio,job,mock.Mock(),mock.Mock(),cancelled):
            self.fail("Cancelled handoff must not generate")
        self.assertEqual(self.calls[-1],("/api/v1/models/unload",dict(instance_id="larger-new")))
        self.assertNotIn("/v1/chat/completions",[r for r,_ in self.calls])
