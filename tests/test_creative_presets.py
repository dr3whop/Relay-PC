"""Validate reviewed Studio inputs, graph bindings and paired render receipts."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from starlette.testclient import TestClient

import comfy_auto
import comfy_jobs
import comfy_receipts
import comfy_runtime
import creative_presets as studio
import projects
import relay
from tests.test_access import ScriptedStudio
from tests.test_comfy_auto import _info, _inputs, _IMAGE
from tests.test_vision_images import raster


def settings(**fields):
    return dict(dict(preset="stock-image",prompt="A folded paper boat",source=None,aspect="square",
                     seconds=None,seed=18,adapter=0,quality="draft"),**fields)


class CreativeGraphs(TestCase):
    def test_reviewed_motion_has_selected_seed_aspect_and_matching_lora_pair(self):
        value=studio.validate(settings(preset="wan-photo",source="boat.png",aspect="portrait",seconds=5,adapter=.75))
        graph=studio.compile_graph(_info(),value,_IMAGE)
        latent,=_inputs(graph,"WanImageToVideo")
        self.assertEqual((latent["width"],latent["height"],latent["length"]),(480,832,81))
        self.assertEqual([row["strength_model"] for row in _inputs(graph,"LoraLoaderModelOnly")],[.75,.75])
        self.assertEqual([row["noise_seed"] for row in _inputs(graph,"KSamplerAdvanced")],[18,18])
        self.assertEqual(comfy_receipts._seed(graph,"90",True,5),18)
        damaged=_info()
        damaged["LoraLoaderModelOnly"]["input"]["required"]["lora_name"][0].pop()
        with self.assertRaisesRegex(ValueError,"both compatible"):
            studio.compile_graph(damaged,value,_IMAGE)
        for node in ("SaveVideo","VAEDecodeTiled","WanImageToVideo"):
            missing=_info(); del missing[node]
            with self.assertRaises(ValueError):
                studio.compile_graph(missing,value,_IMAGE)

    def test_still_aspect_and_unsafe_settings(self):
        graph=studio.compile_graph(_info(),settings(aspect="portrait"),None)
        size,=_inputs(graph,"EmptyHunyuanLatentVideo")
        self.assertEqual((size["width"],size["height"]),(384,512))
        self.assertEqual(graph["90"]["class_type"],"SaveImage")
        for bad in (settings(seed=True),settings(seed=2**53),settings(adapter=.99),settings(seconds=5),
                    settings(preset="wan-photo",source="../a.png",seconds=5),settings(graph={}),
                    settings(preset="ltx-photo",source="boat.png",aspect="landscape",seconds=5),
                    settings(preset="sound-effects"),settings(preset="custom-node-url")):
            with self.assertRaises(ValueError):
                studio.validate(bad)

    def test_changed_preset_version_is_rejected_before_starting_worker(self):
        job={"option":"auto-image","context":{"creativeRender":dict(settings(),version=0)}}
        with mock.patch.object(comfy_runtime,"ready") as ready:
            with self.assertRaisesRegex(ValueError,"preset changed"):
                comfy_runtime.prepare(None,job,lambda:None,lambda _:None,lambda:False)
        ready.assert_not_called()


class CreativeRoutes(TestCase):
    def setUp(self):
        folder=self.enterContext(TemporaryDirectory())
        self.core=relay.Relay(folder,ScriptedStudio())
        self.addCleanup(self.core.close)
        self.core.persist("model","fixture")
        token=self.core.login("desktop",self.core.pin)["token"]
        self.owner={"Origin":relay.LOCAL,"Authorization":"Bearer "+token,"X-Relay":"1"}
        self.client=self.enterContext(TestClient(relay.make_app(self.core),base_url=relay.LOCAL,client=("127.0.0.1",5500)))
        self.enterContext(mock.patch.object(studio,"_preflight",return_value={"state":"ready","message":"Stock fixture approved."}))

    def phone(self,name):
        origin="https://studio-fixture.example.ts.net"
        offer=self.client.post("/api/pair",headers=self.owner,json={"origin":origin}).json()
        headers={"Origin":origin,"Tailscale-User-Login":name+"@example.test","X-Relay":"1"}
        login=self.client.post("/api/login",headers=headers,json={"code":offer["code"]}).json()
        return dict(headers,Authorization="Bearer "+login["token"])

    def call(self,op,headers=None,status=200,**data):
        response=self.client.post("/api/creative-studio",headers=headers or self.owner,json={"op":op,**data})
        self.assertEqual(response.status_code,status,response.text)
        return response.json()

    def test_paired_review_attaches_only_a_project_photo_and_rejects_forged_markers(self):
        phone=self.phone("one")
        second=self.phone("two")
        upload=self.client.post("/api/upload?name=local-photo.png",headers=phone|{
            "Content-Type":"application/octet-stream"},content=raster())
        self.assertTrue(upload.is_success,upload.text)
        source=upload.json()["name"]
        draft=settings(preset="wan-photo",source=source,aspect="landscape",seconds=5)
        self.call("review",phone,400,settings=draft,rights=False)
        self.call("review",second,400,settings=draft,rights=True)
        review=self.call("review",phone,settings=draft,rights=True)
        self.call("queue",second,400,review=review["review"])
        job=self.call("queue",phone,review=review["review"])
        self.assertEqual(self.call("queue",phone,review=review["review"]),job)
        row=self.core.job(job["id"])
        self.assertEqual((row["mode"],row["option"],row["files"]),("comfy","auto-animate",[source]))
        self.assertEqual(row["context"]["initialFrame"],sha256(raster()).hexdigest())
        self.assertEqual(row["context"]["creativeRender"]["version"],studio.VERSION)
        self.assertEqual([j["id"] for j in self.call("list",phone)["jobs"]],[row["id"]])
        self.assertEqual(self.call("list",second)["jobs"],[])
        forged=self.client.post("/api/submit",headers=phone,
            json={"mode":"comfy","option":"auto-animate","prompt":"forgery","creativeRender":draft})
        self.assertEqual(forged.status_code,400)

    def test_stopped_receipt_draft_is_rechecked_without_resubmission(self):
        phone=self.phone("one")
        review=self.call("review",phone,settings=settings(),rights=True)
        job=self.call("queue",phone,review=review["review"])
        expected=raster()
        graph=studio.compile_graph(_info(),settings(),None)
        binding=sha256(json.dumps({"prompt":graph},allow_nan=False).encode()).hexdigest()
        upload=comfy_receipts.RenderImage("boat.png","","90",18,sha256(expected).hexdigest(),expected,binding)
        receipt=comfy_receipts.Receipt("verified","fixture-prompt","OK",upload)
        with mock.patch.object(comfy_runtime,"prepare",return_value=(graph,18)), \
             mock.patch.object(comfy_jobs,"_post",return_value=comfy_receipts.Receipt("pending","fixture-prompt","OK")) as send, \
             mock.patch.object(comfy_receipts,"poll",return_value=receipt):
            self.assertTrue(self.core.process_one())
        send.assert_called_once()
        job=self.core.job(job["id"])
        self.assertEqual(job["state"],"done",job["error"])
        output=self.client.post("/api/download",headers=phone,json={"name":job["output"]})
        self.assertEqual(output.content,expected)
        self.assertEqual(projects.workspace(False,{"id":job["actor"]}),job["project"])
        self.assertEqual(self.call("list",phone)["jobs"][0]["receipt"]["seed"],"18")
        self.core.update(job["id"],state="failed")
        with mock.patch.object(comfy_jobs,"_post") as submit:
            self.call("recheck",phone,id=job["id"])
            self.assertTrue(self.core.process_one())
            submit.assert_not_called()
        self.assertEqual(self.core.job(job["id"])["state"],"done")

    def test_same_seed_receipt_from_a_different_graph_cannot_publish(self):
        review=self.call("review",settings=settings(),rights=True)
        jid=self.call("queue",review=review["review"])["id"]
        png=raster()
        graph=studio.compile_graph(_info(),settings(),None)
        unrelated=comfy_receipts.RenderImage("boat.png","","90",18,sha256(png).hexdigest(),png,"0"*64)
        ack=comfy_receipts.Receipt("pending","fixture-invalid","OK")
        with mock.patch.object(comfy_runtime,"prepare",return_value=(graph,18)), \
             mock.patch.object(comfy_jobs,"_post",return_value=ack), \
             mock.patch.object(comfy_receipts,"poll",return_value=comfy_receipts.Receipt("verified","fixture-invalid","OK",unrelated)):
            self.assertTrue(self.core.process_one())
        row=self.core.job(jid)
        self.assertEqual(row["state"],"failed")
        self.assertIn("different graph or seed",row["error"])
        self.assertFalse(row["output"])

    def test_setup_issue_and_expired_review_cannot_submit(self):
        with mock.patch.object(studio,"_preflight",return_value={"state":"assets","message":"Install reviewed checkpoint."}):
            review=self.call("review",settings=settings(),rights=True)
            self.call("queue",status=400,review=review["review"])
        review=self.call("review",settings=settings(),rights=True)
        for item in self.core.creative_reviews.values():
            item["expires"]=0
        self.call("queue",status=400,review=review["review"])
        self.assertFalse(self.core.many("SELECT id FROM jobs"))

    def test_editable_prompt_draft_uses_ora_path_without_rendering(self):
        job=self.call("refine",settings=settings())
        self.core.studio.steps=["Fixed camera. A folded paper boat glides across a shallow stream."]
        with mock.patch.object(comfy_jobs,"execute") as render:
            self.assertTrue(self.core.process_one())
            render.assert_not_called()
        row=self.core.job(job["id"])
        self.assertIn("Fixed camera",row["answer"],row["error"])
        messages,tools=self.core.studio.requests[0]
        self.assertFalse(tools)
        self.assertIn("folded paper boat",messages[1]["content"])
