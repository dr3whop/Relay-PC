"""Synthetic LM Studio catalog and completions. Never contact or start an engine."""
from io import BytesIO
import json
from types import SimpleNamespace
from unittest import TestCase, mock

from gpu_queue import GPUQueue
from model import Studio, Stopped
import desktop_talk
import task_planning
from qwen_runtime import NINE, ORA, resident, resolve


def entry(name, loaded=True, **overrides):
    row=dict(key=name,type="llm",format="gguf",loaded_instances=[dict(id=name)] if loaded else [],
             capabilities=dict(trained_for_tool_use=True))
    return dict(row,**overrides)


def response(data):
    return mock.Mock(),BytesIO(json.dumps(data).encode())


class RuntimeTests(TestCase):
    def test_resident_ora_is_required_even_with_9b_loaded(self):
        self.assertEqual(resident([entry(NINE),entry(ORA)]),ORA)
        with self.assertRaisesRegex(ValueError, "Load Qwen4 35B Ora"):
            resident([entry(ORA,False),entry(NINE)])
        self.assertEqual(resident([entry(ORA)],tools=True),ORA)
        for capabilities in ({},None,"yes",{"trained_for_tool_use":1}):
            with self.assertRaises(ValueError):
                resident([entry(ORA,capabilities=capabilities)],tools=True)

    def test_ambiguous_or_unavailable_models_never_trigger_load_or_substitution(self):
        for rows in ([],None,[entry(NINE,False)],[entry("another")],[entry(ORA,False),entry(ORA)],
                     [entry("unknown",loaded_instances=[dict(id=ORA)]),entry(NINE)],
                     [entry(ORA,loaded_instances=[dict(id="custom")]),entry(NINE)],
                     [entry(NINE,device_identifier="other")],[entry(ORA,type="embedding")],
                     [entry(ORA,loaded_instances=None)],[entry(NINE,format="other")]):
            with self.subTest(rows=rows),self.assertRaises(ValueError):
                resident(rows)

    def test_offline_explicit_choices_and_cancellation_do_not_probe(self):
        client=Studio()
        with mock.patch.object(client,"http") as http:
            for key in (NINE,"other","qwen4-35b-a3b-ora-custom"):
                self.assertEqual(resolve(client,key,lambda:False),key)
            with self.assertRaises(Stopped):
                resolve(client,ORA,lambda:True)
            client.offline=True
            self.assertEqual(resolve(client,ORA,lambda:False),ORA)
            http.assert_not_called()

    def test_planner_and_talk_recover_ora_on_next_turn_without_replaying(self):
        client=Studio()
        core=SimpleNamespace(studio=client,gpu=GPUQueue())
        inputs=dict(request="Explain evaporation.",allow_lookup=False,question="",research="",attachments=0)
        state=[entry(ORA,False),entry(NINE)]
        calls=[]
        def send(path,payload=None,**options):
            if path=="/api/v1/models":
                return response(dict(models=state))
            self.assertEqual(path,"/v1/chat/completions")
            self.assertEqual(payload["reasoning_effort"],"none")
            calls.append(payload["model"])
            if "response_format" in payload:
                content=json.dumps(dict(result="answer",basis="current",topic="",reasoning=False,preview=False))
            else:
                content="Water changes into vapor."
            return response(dict(choices=[dict(finish_reason="stop",message=dict(content=content))]))
        with mock.patch.object(Studio,"http",side_effect=send):
            with self.assertRaises(task_planning.PlannerUnavailable):
                task_planning.decide(core,ORA,inputs,lambda:False)
            with self.assertRaisesRegex(ValueError, "Load Qwen4 35B Ora"):
                desktop_talk._ask(client,NINE,[],lambda:False)
            self.assertFalse(calls)
            state[:] = [entry(ORA), entry(NINE)]
            self.assertEqual(task_planning.decide(core,ORA,inputs,lambda:False).result,"answer")
            self.assertIn("vapor",desktop_talk._ask(client,NINE,[],lambda:False))
        self.assertEqual(calls,[ORA,ORA])

    def test_transport_failure_does_not_retry_a_completion(self):
        client=Studio()
        replies=[response(dict(models=[entry(ORA),entry(NINE)])),TimeoutError()]
        with mock.patch.object(client,"http",side_effect=replies) as http:
            with self.assertRaises(TimeoutError):
                desktop_talk._ask(client,ORA,[],lambda:False)
            self.assertEqual(http.call_count,2)
            self.assertEqual(http.call_args.args[1]["model"],ORA)
