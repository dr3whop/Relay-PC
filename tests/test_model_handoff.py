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


class RoutingTests(TestCase):
    def test_decisions_with_constraints_and_dependencies(self):
        for mode, prompt in (
            ("docx", "Which supplier should I choose for 240 labels? North charges a $36 setup fee plus "
             "$0.12 per label. South charges $12 plus $0.24 per label. Work out both totals, find the "
             "break-even quantity, and put the decision in a Word document."),
            ("chat", "I need exactly 53 pieces. Packs of 8 cost $19, packs of 5 cost $13, and singles "
             "cost $4. Which mix minimizes the price? Show the quantities and total."),
            ("chat", "Four crates named A, B, C, D must be arranged. C is immediately before A. "
             "D is not first. B comes after A and before D. What is the only order?"),
            ("chat", "Give me a detailed rollout plan with milestones, dependencies, risks and fallback options."),
            ("chat", "Compare renting and buying in terms of cost, maintenance and flexibility."),
            ("chat", "I have 75 seats to fill. Plan A has a $120 base fee and $4 per person, "
                     "plan B is $6 per person. Which plan is cheaper, and by how much?"),
            ("chat", "Compare the strengths and weaknesses of local and remote backups."),
            ("chat", "Should we choose the train or the bus given our budget and deadline?"),
            ("chat", "Plan a two-day itinerary with three stops each day, minimizing travel time "
             "and staying under $200."),
            ("chat", "Solve this logic puzzle. Alice is before Bob, Clara is after Bob. Who is second?"),
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(handoff.reason(prompt, mode))

    def test_research_and_file_synthesis(self):
        for mode in ("docx", "xlsx", "pptx"):
            self.assertTrue(handoff.reason("Put the findings in a document.", mode, research=True))
            self.assertFalse(handoff.reason("Put this sentence in a document.", mode))
        self.assertTrue(handoff.reason("Compare the two sources.", research=True))
        self.assertTrue(handoff.reason("Read options.txt, weigh the constraints, pick the best fit, "
                                       "and put the result in three PowerPoint slides.", "pptx", 1))
        self.assertTrue(handoff.reason("Which option would you recommend?", "chat", 1))
        self.assertFalse(handoff.reason("Summarize this page.", research=True))
        self.assertFalse(handoff.reason("Copy the attached note into a Word document.", "docx", 1))
        self.assertFalse(handoff.reason("Compare these tabs.", "desktop", research=True))

    def test_simple_tasks_and_mentions_stay_on_base_model(self):
        for prompt in ("What does an architect do?", "Define the word debug.",
                       "Explain what a research paper is.", "Write a short sentence about a science test.",
                       "Can you use the reasoning model?", "What is a logic puzzle?",
                       "How do I switch to a larger model?", "Explain why we use the reasoning model.",
                       "Quote the phrase 'use the stronger model' exactly.", "Repeat “think hard” twice.",
                       "Write two bullet points about the design of a pencil.", "What is 15% of 80?",
                       "A takes 7 min. B needs A and takes 5 min. C takes 11 min. "
                       "Two workers can run jobs concurrently. Earliest finish?"):
            with self.subTest(prompt=prompt):
                self.assertFalse(handoff.reason(prompt))
        for prompt in ("Create a text file named test.txt with the word Hello.",
                       "Create a file named plan.txt and write Hello in it.",
                       "Create two files in Relay Files: alpha.txt and beta.md. "
                       "Put violet in the first and amber in the second."):
            with self.subTest(prompt=prompt):
                self.assertFalse(handoff.reason(prompt, "agent"))

    def test_explicit_reasoning_and_opt_out(self):
        for request in ("Use the reasoning model.", "Hand this off to a stronger model.",
                        "Don't use 9B. Use the stronger model.",
                        "Please ask the 35B model.", "Think hard about why the printer stalls."):
            self.assertEqual(handoff.reason(request), "Requested reasoning model")
        for refusal in ("Don't use 35B.", "Stick with the current model.", "Keep it on 9B.",
                        "Don’t switch models.", "Do not hand this off to a larger model.",
                        "Without handing off.", "No hand-off.", "Do not switch.", "Stay on the current model."):
            with self.subTest(refusal=refusal):
                self.assertTrue(handoff.declined(refusal))
                self.assertFalse(handoff.reason("Compare and contrast these options. " + refusal,
                                                "docx", 2, research=True))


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

    def test_auto_skips_another_35b_variant_but_explicit_selection_still_works(self):
        current=dict(entry("Qwen4-35B-A3B-Ora",18,True),params_string="256x23B")
        other=dict(entry("publisher/qwen4_35b_a3b-uncensored-heretic-v3",36),params_string="256x23B")
        self.catalog=[current,other]
        alias=current["loaded_instances"][0]["id"]
        self.core.persist("model",alias)
        self.assertEqual(self.finish(self.queue())["model"],alias)
        self.assertEqual([r for r,_ in self.calls],["/api/v1/models","/v1/chat/completions"])
        self.core.persist("reasoning_model",other["key"])
        self.assertEqual(self.finish(self.queue())["model"],other["key"]+"-new")

    def test_auto_rejects_equal_or_smaller_totals_even_with_more_bytes(self):
        current=dict(entry("chat",9),params_string="9B")
        larger=dict(entry("larger",15),params_string="12B")
        for size in ("9.0B","7.5B","980M"):
            with self.subTest(size=size):
                alternate=dict(entry("alternate",25),params_string=size)
                self.assertIs(handoff._choose([current,larger,alternate],"chat","",True),larger)
        base=entry("qwen3.5-9b",9)
        self.assertIsNone(handoff._choose([base,entry("qwen3.5-9b-q8",12),entry("qwen3.5-4b",11)],
                                           base["key"],"",True))

    def test_auto_allows_9b_to_35b_and_falls_back_to_bytes_for_unknown_sizes(self):
        current=dict(entry("qwen3.5-9b",9),params_string="9B")
        for key,size in (("qwen4-35b-a3b","256x23B"),("other",None),("unknown",{})):
            with self.subTest(key=key):
                candidate=dict(entry(key,20),params_string=size)
                self.assertIs(handoff._choose([current,candidate],current["key"],"",True),candidate)

    def test_snapshot_beats_later_changes_and_already_loaded_instance_is_never_unloaded(self):
        self.core.persist("reasoning_model","specific")
        self.catalog[-1]=entry("specific",13,True)
        task=self.queue("Use the reasoning model for this question.")
        self.core.persist("reasoning_model","larger")
        self.assertEqual(self.finish(task)["model"],"specific-loaded")
        self.assertEqual([r for r,_ in self.calls],["/api/v1/models","/v1/chat/completions"])

    def test_document_retry_uses_original_chat_after_borrowed_model_is_released(self):
        ticket=self.core.dispatch("submit",dict(mode="docx",saveCopy=True,requestId="a"*32,
            prompt="Use the reasoning model to explain friction."),"desktop",self.auth)
        with mock.patch.object(self.core.studio,"generate",side_effect=ValueError("Interrupted")):
            self.assertTrue(self.core.process_one())
        first=self.core.job(ticket["id"])
        self.assertEqual((first["state"],first["model"]),("failed","larger-new"))
        self.assertEqual(self.calls[-1],("/api/v1/models/unload",dict(instance_id="larger-new")))
        self.core.persist("model","changed")
        self.core.persist("reasoning_model","specific")
        self.fail_load=True
        self.calls.clear()
        self.core.dispatch("action",dict(id=ticket["id"],action="retry"),"desktop",self.auth)
        result=self.finish(ticket["id"])
        self.assertEqual([r for r,_ in self.calls],["/api/v1/models","/api/v1/models/load","/v1/chat/completions"])
        self.assertEqual(self.calls[1][1]["model"],"larger")
        self.assertEqual((self.calls[2][1]["model"],result["model"]),("chat","chat"))
        self.assertEqual(len(self.core.desk.listing()),1)

    def test_document_retry_with_receipt_preserves_model_without_generating(self):
        ticket=self.core.dispatch("submit",dict(mode="docx",saveCopy=True,requestId="b"*32,
            prompt="Use the reasoning model to explain friction."),"desktop",self.auth)
        with mock.patch("document_operations.make_file",side_effect=OSError("Interrupted")):
            self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(ticket["id"])["state"],"failed")
        self.calls.clear()
        self.core.dispatch("action",dict(id=ticket["id"],action="retry"),"desktop",self.auth)
        self.assertEqual(self.finish(ticket["id"])["model"],"larger-new")
        self.assertEqual(self.calls,[])
        self.assertEqual(len(self.core.desk.listing()),1)

    def test_ambiguous_instances_fall_back_unless_one_alias_matches(self):
        for selection,ids,other,expected in (
                ("",["first","second"],[],"chat"),
                ("larger",["second","first"],[],"chat"),
                ("first",["second","first"],[],"first"),
                ("",["shared"],["shared"],"chat"),
                ("larger",["shared"],["shared"],"chat"),
                ("",["specific"],[],"chat"),
                ("larger",["larger","larger"],[],"chat")):
            with self.subTest(selection=selection,ids=ids):
                self.calls.clear()
                self.core.persist("reasoning_model",selection)
                self.catalog[1]["loaded_instances"]=[dict(id=i) for i in ids]
                self.catalog[2]["loaded_instances"]=[dict(id=i) for i in other]
                result=self.finish(self.queue())
                self.assertEqual([r for r,_ in self.calls],["/api/v1/models","/v1/chat/completions"])
                self.assertEqual((result["model"],self.calls[-1][1]["model"]),(expected,expected))
        self.calls.clear()
        self.core.persist("reasoning_model","")
        self.catalog=[entry("chat",9,True),entry("larger",35),entry("larger",35,True)]
        self.assertEqual(self.finish(self.queue())["model"],"chat")
        self.assertEqual([r for r,_ in self.calls],["/api/v1/models","/v1/chat/completions"])

    def test_unusable_instance_inventory_prevents_loading(self):
        for bad in (None,1,[None],[dict(id="")],[dict(id="  ")]):
            with self.subTest(bad=bad):
                self.calls.clear()
                self.catalog[-1]=dict(type="vlm",loaded_instances=bad)
                self.assertEqual(self.finish(self.queue())["model"],"chat")
                self.assertEqual([r for r,_ in self.calls],["/api/v1/models","/v1/chat/completions"])
        self.idle.assert_not_called()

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
