"""Model stream and task recovery tests. Everything is local and synthetic."""
from copy import deepcopy
import io
import json
from unittest.mock import Mock, patch

from model import Studio
from relay import history_window
from tests.test_relay import Base, simulated_model
from vision_models import model_guide


def tool(name, /, **args):
    return {"content":"","tool_calls":[{"id":"call","type":"function",
        "function":{"name":name,"arguments":json.dumps(args)}}]}, "tool_calls"


class RecoveryTests(Base):
    def run_steps(self, mode, *steps):
        self.r.persist("model","Qwen4-local")
        self.calls=[]
        self.budgets=[]
        def reply(model,messages,tools,progress,cancelled):
            self.calls.append((deepcopy(messages),deepcopy(tools)))
            self.budgets.append(self.r.studio.budget)
            return steps[len(self.calls)-1]
        with patch.object(self.r.studio,"generate",side_effect=reply):
            job=self.dispatch("submit",mode=mode,prompt="Complete the task.")
            self.r.process_one()
            return self.r.job(job["id"])

    def test_invisible_response_retries_once_and_keeps_calculation(self):
        job=self.run_steps("agent",tool("calculate",expression="2+3"),
            ({"content":"<think>private text</think>"},"length"),
            tool("write_file",name="result.md",content="Answer 5"))
        self.assertEqual(job["state"],"review",job)
        self.assertEqual(job["plan"]["content"],"Answer 5")
        self.assertEqual(len([e for e in job["events"] if "Calculated" in e]),1)
        self.assertEqual(self.calls[-1][0][-1]["content"],"5")
        self.assertNotIn("private text",str(job))

    def test_incomplete_tool_request_is_never_executed(self):
        truncated,_=tool("write_file",name="partial.md",content="incomplete")
        job=self.run_steps("agent",(truncated,"length"),tool("write_file",name="final.md",content="complete"))
        self.assertEqual(job["state"],"review",job)
        self.assertEqual(job["plan"]["name"],"final.md")
        self.assertNotIn("partial.md",str(self.calls[-1]))
        self.assertEqual(self.budgets,[8192,2048])

    def test_compact_retry_is_limited_to_one_generation(self):
        truncated,_=tool("write_file",name="partial.md",content="incomplete")
        job=self.run_steps("agent",(truncated,"length"),tool("calculate",expression="2+3"),
                           tool("write_file",name="final.md",content="5"))
        self.assertEqual(job["state"],"review")
        self.assertEqual(self.budgets,[8192,2048,8192])
        self.assertIn("last tool call exceeded",self.calls[1][0][0]["content"])
        self.assertNotIn("last tool call exceeded",self.calls[-1][0][0]["content"])

    def test_recent_turn_preserves_tail_within_history_budget(self):
        draft="A"*2700+"FINAL"
        rows=[dict(prompt="Check the code",answer=draft)]
        rows.extend(dict(prompt="B"*3500+"LATEST",answer="C"*5000+"END") for _ in range(7))
        history=history_window(rows)
        self.assertEqual(history[-1],("Check the code",draft))
        self.assertTrue(history[0][0].endswith("LATEST"))
        self.assertTrue(history[0][1].endswith("END"))
        self.assertLessEqual(sum(len(q)+len(a) for q,a in history),28800)

    def test_long_tool_stream_counts_progress_without_exposing_arguments(self):
        s=Studio()
        response=Mock()
        response.getheader.return_value="text/event-stream"
        delta={"tool_calls":[{"index":0,"function":{"name":"write_file","arguments":"private"*80}}]}
        frame={"choices":[{"delta":delta,"finish_reason":"length"}]}
        response.__iter__=Mock(return_value=iter([b"data: "+json.dumps(frame).encode()]))
        stages=[]
        s.stage=stages.append
        with patch.object(s,"http",return_value=(Mock(),response)):
            s.generate("synthetic",[],[],lambda *_:None,lambda:False)
        self.assertIn("560 characters generated",str(stages))
        self.assertNotIn("private",str(stages))

    def test_continuation_preserves_csv_and_does_not_publish_an_unfinished_file(self):
        first=({"content":"City,Number\nA,2\n"},"length")
        job=self.run_steps("xlsx",first,({"content":"B,3\n"},"stop"))
        self.assertEqual(job["state"],"review",job)
        self.assertEqual(job["plan"]["content"].splitlines(),["City,Number","A,2","B,3"])
        job=self.run_steps("xlsx",first,first,first)
        self.assertEqual(job["state"],"failed")
        self.assertIsNone(job["plan"])
        self.assertIn("City,Number",job["answer"])
        self.assertEqual(len(self.calls),3)

    def test_duplicate_tool_calls_are_bounded(self):
        repeated=tool("calculate",expression="2*3")
        job=self.run_steps("agent",repeated,repeated,repeated,({"content":"I calculated six."},"stop"))
        self.assertEqual(job["state"],"done",job)
        self.assertEqual(len([e for e in job["events"] if "Calculated" in e]),1)
        self.assertEqual(self.calls[-1][1],[])
        self.assertIn("six",job["answer"])

    def test_reasoning_only_is_bounded_and_does_not_leak(self):
        response=Mock()
        response.getheader.return_value="text/event-stream"
        line=b'data: {"choices":[{"delta":{"reasoning_content":"private text"}}]}\n'
        response.__iter__=Mock(side_effect=lambda: iter([line]*450))
        self.r.persist("model","Qwen4-local")
        with patch.object(self.r.studio,"http",return_value=(Mock(),response)) as request:
            job=self.dispatch("submit",mode="agent",prompt="Make a file.")
            self.r.process_one()
        result=self.r.job(job["id"])
        self.assertEqual(request.call_count,2)
        self.assertEqual(result["state"],"failed",result)
        self.assertNotIn("private text",str(result))
        self.assertNotIn("private text",str(request.call_args_list))

    def test_quick_setting_and_preservation_of_default(self):
        with simulated_model() as service:
            self.r.studio=Studio(service.server_port)
            self.r.studio.token=""
            self.r.persist("model","Qwen4-local")
            job=self.dispatch("submit",mode="chat",prompt="Hello")
            self.r.process_one()
            self.assertEqual(self.r.job(job["id"])["state"],"done")
            self.assertEqual(service.records[0]["reasoning_effort"],"none")
            self.dispatch("configure",model="Qwen-test",fast=False)
            self.dispatch("configure",model="Qwen-test")
            self.assertFalse(self.dispatch("home")["fast"])
            self.r.persist("model","Qwen4-local")
            self.dispatch("submit",mode="chat",prompt="Hello")
            self.r.process_one()
            self.assertNotIn("reasoning_effort",service.records[-1])

    def test_compact_qwen_quick_mode_only(self):
        with simulated_model() as service:
            client=Studio(service.server_port)
            for quick in (True,False):
                client.fast=quick
                client.generate("qwen3.5-9b",[dict(role="user",content="Hello")],[],lambda *_:None,lambda:False)
                self.assertEqual(service.records[-1].get("reasoning_effort"),"none" if quick else None)

    def test_model_recommendations_match_capabilities_and_actual_context(self):
        rows=[dict(key="big",type="llm",size_bytes=30_000_000_000,
                   capabilities=dict(vision=False),max_context_length=120000,
                   loaded_instances=[dict(id="loaded",config=dict(context_length=8192))]),
              dict(key="eye",type="llm",size_bytes=5_000_000_000,
                   capabilities=dict(vision=True,trained_for_tool_use=True)),
              dict(key="embedding",type="embedding",size_bytes=50_000_000_000)]
        studio=Mock()
        studio.http.return_value=(Mock(),io.BytesIO(json.dumps({"models":rows}).encode()))
        guide=model_guide(studio,["loaded","eye"])
        self.assertEqual(guide["recommended"],dict(model="loaded",agent_model="eye",vision_model="eye"))
        self.assertIn("8,192 tokens loaded",guide["guide"]["loaded"]["detail"])
        self.assertNotIn("embedding",guide["guide"])
