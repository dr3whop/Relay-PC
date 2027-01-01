"""Validate reviewed Studio inputs, graph bindings and paired render receipts."""
from dataclasses import replace
from hashlib import sha256
from http.client import HTTPException
import json
import os
from pathlib import Path
from stat import S_IFREG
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

    def test_studio_motion_requires_the_reviewed_root_pair_at_review_and_render(self):
        value=studio.validate(settings(preset="wan-motion",seconds=1))
        stock=[comfy_auto.FILES[role] for role in ("t2v_high","t2v_low")]
        variants=list(comfy_auto._KJ)
        root=Path("synthetic-stock-inventory")
        sizes={root/"models"/asset.folder/asset.name:asset.size
               for asset in studio.PRESETS["wan-motion"].assets}
        core=mock.Mock()
        core.desk.files=root
        job={"option":"auto-video","files":[],
             "context":{"creativeRender":dict(value,version=studio.VERSION),"videoSeconds":1}}
        for advertised,expected in (
            (variants,stock),
            ([stock[0],*variants],[stock[1]]),
            (["other/"+name for name in stock],stock),
            ([*stock,*variants],[]),
        ):
            with self.subTest(advertised=advertised):
                info=_info()
                info["UNETLoader"]["input"]["required"]["unet_name"][0]=advertised
                with (
                    mock.patch.object(comfy_runtime,"root",return_value=root),
                    mock.patch.object(Path,"stat",autospec=True,side_effect=lambda path:mock.Mock(
                        st_mode=S_IFREG,st_size=sizes[path],st_dev=1,st_ino=1,st_mtime_ns=1,st_ctime_ns=1)),
                    mock.patch.object(studio,"disk_usage",return_value=mock.Mock(free=8*2**30)),
                    mock.patch.object(comfy_runtime,"request",side_effect=[{},info]),
                    mock.patch.object(comfy_runtime,"_worker_args"),
                ):
                    review=studio._preflight(core,value)
                    _, inventory=studio._asset_inventory(root,studio.PRESETS["wan-motion"])
                    job["context"]["creativeRender"]["stockInventory"]=studio._inventory_stamp(root,inventory)
                    with mock.patch.object(comfy_runtime,"ready"), \
                            mock.patch.object(comfy_runtime,"_metadata",return_value=info):
                        if expected:
                            self.assertEqual(review["state"],"assets")
                            self.assertEqual(review["missing"],expected)
                            self.assertIn("reviewed stock Wan",review["message"])
                            with self.assertRaisesRegex(ValueError,"reviewed stock Wan"):
                                comfy_runtime.prepare(core,job,lambda:None,lambda _:None,lambda:False)
                        else:
                            self.assertEqual(review["state"],"ready")
                            self.assertEqual(review["stockInventory"],job["context"]["creativeRender"]["stockInventory"])
                            graph,seed=comfy_runtime.prepare(core,job,lambda:None,lambda _:None,lambda:False)
                            self.assertEqual(seed,value["seed"])
                            self.assertEqual([node["unet_name"] for node in _inputs(graph,"UNETLoader")],stock)
        info=_info()
        info["UNETLoader"]["input"]["required"]["unet_name"][0]=variants
        graph=comfy_auto.build(info,"video",value["prompt"],value["seed"],video_seconds=1)
        self.assertEqual([node["unet_name"] for node in _inputs(graph,"UNETLoader")],variants)

    def test_studio_preflight_only_initial_connection_refusal_permits_lazy_queue(self):
        valid={"system":{"comfyui_version":"fixture","argv":[
            "--offline","--disable-all-custom-nodes","--disable-metadata","--listen","127.0.0.1"]}}
        wrong={"system":{"comfyui_version":"fixture","argv":[]}}
        unavailable=(TimeoutError, ConnectionResetError, HTTPException, OSError)
        cases=[
            ([ConnectionRefusedError()], "stopped", "can try to start", 1),
            ([wrong], "worker", "incompatible stock ComfyUI configuration", 1),
            ([ValueError("invalid identity response")], "worker", "could not verify", 1),
            ([valid, _info()], "ready", "inventory checked", 2),
            ([valid, []], "worker", "did not return its node inventory", 2),
        ]
        cases.extend(([error()], "worker", "could not verify", 1) for error in unavailable)
        cases.extend(([valid, error()], "worker", "node inventory on port 8197 could not be verified", 2)
                     for error in (*unavailable, ConnectionRefusedError, ValueError))
        core=mock.Mock()
        for replies,state,phrase,count in cases:
            with self.subTest(error=replies), \
                    mock.patch.object(comfy_runtime,"root",return_value=Path("fixture")), \
                    mock.patch.object(comfy_runtime,"port",return_value=8197), \
                    mock.patch.object(studio,"disk_usage",return_value=mock.Mock(free=8*2**30)), \
                    mock.patch.object(comfy_runtime,"request",side_effect=replies) as request:
                result=studio._preflight(core,settings())
                self.assertEqual(result["state"],state)
                self.assertIn(phrase,result["message"])
                self.assertEqual(request.call_count,count)

    def test_studio_invalid_root_or_stock_port_blocks_before_probing(self):
        core=mock.Mock()
        for invalid in ("root","port"):
            with self.subTest(invalid=invalid), \
                    mock.patch.object(comfy_runtime,"root",return_value=Path("fixture")) as root, \
                    mock.patch.object(comfy_runtime,"port",return_value=8197) as port, \
                    mock.patch.object(studio,"disk_usage",return_value=mock.Mock(free=8*2**30)), \
                    mock.patch.object(comfy_runtime,"request") as request:
                (root if invalid=="root" else port).side_effect=ValueError("invalid fixture")
                result=studio._preflight(core,settings())
                self.assertEqual(result["state"],"setup")
                self.assertIn("main.py" if invalid=="root" else "automatic stock ComfyUI port",result["message"])
                request.assert_not_called()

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
        self.preflight=studio._preflight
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

    def test_stock_motion_rechecks_reviewed_inventory_through_submission(self):
        stock=studio.PRESETS["wan-motion"]
        fixture=replace(stock,assets=tuple(replace(asset,size=1) for asset in stock.assets))
        draft=settings(preset="wan-motion",seconds=1)
        info=_info()
        for changed in ("root","missing","wrong size","same size after compile","unchanged"):
            with self.subTest(changed=changed), TemporaryDirectory() as folder:
                root=Path(folder)/"reviewed"
                alternate=Path(folder)/"alternate"
                for app in (root,alternate):
                    for asset in fixture.assets:
                        path=app/"models"/asset.folder/asset.name
                        path.parent.mkdir(parents=True,exist_ok=True)
                        path.write_bytes(b"A")
                first=fixture.assets[0]
                path=root/"models"/first.folder/first.name
                compiler=studio.compile_graph

                def metadata(*args,**kwargs):
                    if changed=="missing":
                        path.unlink()
                    if changed=="wrong size":
                        path.write_bytes(b"AB")
                    return info

                def compile_graph(*args,**kwargs):
                    graph=compiler(*args,**kwargs)
                    if changed=="same size after compile":
                        timestamp=path.stat().st_mtime_ns
                        path.write_bytes(b"B")
                        os.utime(path,ns=(timestamp,timestamp+2_000_000_000))
                    return graph

                with (
                    mock.patch.dict(studio.PRESETS,{"wan-motion":fixture}),
                    mock.patch.object(studio,"_preflight",wraps=self.preflight),
                    mock.patch.object(comfy_runtime,"root",return_value=root) as installation,
                    mock.patch.object(studio,"disk_usage",return_value=mock.Mock(free=8*2**30)),
                    mock.patch.object(comfy_runtime,"request",side_effect=ConnectionRefusedError),
                    mock.patch.object(comfy_runtime,"ready") as ready,
                    mock.patch.object(comfy_runtime,"_metadata",side_effect=metadata),
                    mock.patch.object(studio,"compile_graph",side_effect=compile_graph) as compile_render,
                    mock.patch.object(comfy_jobs.comfy_assets,"check_media_disk_space"),
                    mock.patch.object(comfy_jobs.comfy_assets,"cleanup_stale_media_temp"),
                    mock.patch.object(comfy_jobs,"_post",side_effect=ValueError("Synthetic submission boundary")) as send,
                ):
                    review=self.call("review",settings=draft,rights=True)
                    self.assertEqual(review["state"],"stopped")
                    self.assertNotIn("stockInventory",review)
                    jid=self.call("queue",review=review["review"])["id"]
                    if changed=="root":
                        installation.return_value=alternate
                    self.assertTrue(self.core.process_one())
                    row=self.core.job(jid)
                    if changed=="unchanged":
                        send.assert_called_once()
                        self.assertIn("Synthetic submission boundary",row["error"])
                    else:
                        send.assert_not_called()
                        self.assertFalse(comfy_jobs.has_receipt(self.core,jid))
                        self.assertIn("review the Studio draft again",row["error"])
                        if changed=="root":
                            ready.assert_not_called()
                        if changed!="same size after compile":
                            compile_render.assert_not_called()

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
