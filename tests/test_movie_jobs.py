"""Personal movie jobs use disposable profiles, simulated ComfyUI and a fake codec worker."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, mock

import numpy as np

import comfy_receipts
import comfy_runtime
import movie_edit
import movie_jobs as films
import movie_plan
import movie_sound
from tests.test_movie_edit import wav
from relay import Relay
from tests.test_access import ScriptedStudio
from tests.test_comfy_jobs import PNG


PLAN = dict(title="Night Passage", premise="A courier has only one night to deliver the letter.",
            shots=[f"Tracking shot along the waterfront past pier number {i} in rain." for i in range(5)])
PROMPT = "Title: " + PLAN["title"] + "\nPremise: " + PLAN["premise"] + "\n" + "\n".join(
    f"Shot {i+1}: {s}" for i, s in enumerate(PLAN["shots"]))


class MovieJobTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="0", RELAY_COMFY_AUTO_PORT="8197"))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch("comfy_assets.gettempdir", return_value=str(self.root)))
        self.enterContext(mock.patch("comfy_runtime.home", return_value=self.root))
        self.disk = self.enterContext(mock.patch("comfy_assets.check_media_disk_space"))
        self.enterContext(mock.patch("movie_jobs.has_vram_headroom", return_value=False))
        self.core = Relay(self.root, ScriptedStudio())
        self.addCleanup(lambda: self.core.close())
        self.owner = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        self.core.persist("model", "local")
        self.posts, self.polls, self.requests = [], [], []
        self.plan = self.enterContext(mock.patch("movie_plan.plan", return_value=PLAN))
        self.direction = dict(plan=PLAN, cast=[[] for _ in range(5)], mood="adventure",
                              narration=["A quiet night in the harbor changes in seconds.",
                                         "A single light shows the way back to shore.",
                                         "Who will still be waiting on the pier?"],
                              music="A sparse instrumental that builds to a bright finish.")
        self.direct = self.enterContext(mock.patch("movie_plan.direct", return_value=self.direction))
        self.still = self.enterContext(mock.patch("comfy_runtime.prepare_still", side_effect=self.make_still))
        self.frames = []
        self.motion = self.enterContext(mock.patch("comfy_runtime.prepare_motion", side_effect=self.make_motion))
        self.continue_frame = self.enterContext(mock.patch("movie_edit.continuity_frame",
            side_effect=lambda python, shot, target, **kw: target.write_bytes(b"actor-" + shot.read_bytes())))
        self.voice_check = self.enterContext(mock.patch("movie_sound.preflight"))
        self.ace_check = self.enterContext(mock.patch("ace_music.preflight"))
        self.ace = self.enterContext(mock.patch("ace_music.generate"))
        self.release = self.enterContext(mock.patch("comfy_runtime.release_idle"))
        self.create_sound = films.movie_sound.create
        self.create_sound = movie_sound.create
        self.sound = self.enterContext(mock.patch("movie_sound.create", side_effect=self.narrate))
        self.real_comfy_root = comfy_runtime.root
        self.real_comfy_ready = comfy_runtime.ready
        self.comfy_root = self.enterContext(mock.patch("comfy_runtime.root", return_value=self.root))
        self.enterContext(mock.patch("comfy_runtime.interpreter", return_value=self.root/"python.exe"))
        self.ready = self.enterContext(mock.patch("comfy_runtime.ready"))
        self.request = self.enterContext(mock.patch("comfy_runtime.request",return_value={"sample":"inventory"}))
        self.ltx = self.enterContext(mock.patch("comfy_runtime.require_ltx"))
        self.enterContext(mock.patch("comfy_runtime.prepare", side_effect=self.prepare))
        self.post = self.enterContext(mock.patch("comfy_jobs._post", side_effect=self.send))
        self.poll = self.enterContext(mock.patch("comfy_receipts.poll", side_effect=self.receive))
        self.editor_check = self.enterContext(mock.patch("movie_edit.preflight"))
        self.check = self.enterContext(mock.patch("movie_edit.check_shot"))
        self.edit = self.enterContext(mock.patch("movie_edit.assemble", side_effect=self.assemble))

    def api(self, route, **params):
        return self.core.dispatch(route, params, "desktop", self.owner)

    def submit(self, **params):
        data = dict(mode="comfy", option="auto-movie", prompt=PROMPT, requestId="a"*32)
        data.update(params)
        result = self.api("submit", **data)
        self.jid = result["id"]
        return result

    def run_job(self, expected="done"):
        self.assertTrue(self.core.process_one())
        job = self.core.job(self.jid)
        self.assertEqual(job["state"], expected, job["error"])
        return job

    def prepare(self, core, request, guard, stage, stopped):
        guard()
        self.assertTrue(core.gpu.status()["busy"])
        i = len(self.requests)
        self.assertEqual(request["context"]["videoSeconds"], 5)
        if i < 5:
            self.assertEqual(request["prompt"], PLAN["shots"][i])
        self.requests.append(request)
        return {"90":{"class_type":"SaveVideo", "inputs":{"index":i}}}, i

    def send(self, port, body):
        self.assertEqual(port, 8197)
        self.assertFalse(self.core.lock._is_owned())
        self.posts.append(body)
        movie = self.core.job(self.jid)["context"]["movie"]
        row = movie["shots"][-1] if movie["shots"] else list(movie["stills"].values())[-1]
        self.assertIsNone(row["promptId"])
        self.assertEqual(sha256(body).hexdigest(), row["graph"])
        return comfy_receipts.Receipt("pending", f"p{len(self.posts)-1}", "Accepted")

    def receive(self, pid, **kwargs):
        self.polls.append(pid)
        i = int(pid[1:])
        if kwargs["video"]:
            self.assertEqual(kwargs["seconds"], 5)
        else:
            self.assertIn(b"SaveImage", self.posts[i])
        raw = pid.encode()
        image = comfy_receipts.RenderImage(pid+".mp4", "", "90", i, sha256(raw).hexdigest(),
                                           raw, sha256(self.posts[i]).hexdigest())
        return comfy_receipts.Receipt("verified", pid, "OK", image)

    def make_still(self, core, prompt, guard, stage, stopped, *, quality=None):
        guard()
        i = len(self.posts)
        return {"90":{"class_type":"SaveImage", "inputs":{"index":i}}}, i

    def make_motion(self, core, prompt, data, guard, stage, stopped, *, quality=None):
        guard()
        self.frames.append(data)
        i = len(self.posts)
        return {"90":{"class_type":"SaveVideo", "inputs":{"index":i}}}, i

    def narrate(self, python, root, movie, track, guard, stage, stopped):
        guard()
        self.assertFalse(stopped())
        self.assertEqual(python,self.root/"python.exe")
        self.score = track.read_bytes() if track else None
        self.mix = root/"mix.wav"
        self.mix.write_bytes(wav(data=bytes([4])*48))
        return self.mix

    def assemble(self, python, shots, title, path, **kwargs):
        self.assertEqual(title, PLAN["title"])
        start = self.still.call_count
        self.assertEqual([s.read_bytes() for s in shots], [f"p{i+start}".encode() for i in range(len(shots))])
        path.write_bytes(b"checked movie")

    def test_low_disk_stops_before_comfyui_or_ace_music_starts(self):
        self.submit()
        self.disk.side_effect = ValueError("Low disk space for media")
        self.assertIn("Low disk space", self.run_job("failed")["error"])
        self.post.assert_not_called()
        self.ready.assert_not_called()
        self.ace_check.assert_not_called()
        self.assertFalse(self.core.desk.listing())

    def test_five_bound_shots_one_download_and_no_post_on_duplicate_request(self):
        first = self.submit()
        job = self.run_job()
        self.assertEqual(self.submit(), first)
        self.assertFalse(self.core.process_one())
        self.assertEqual((len(self.posts), self.check.call_count, self.edit.call_count), (5,5,1))
        self.assertIn(PLAN["premise"], job["answer"])
        self.assertIn("Silent", job["answer"])
        self.assertEqual(self.core.desk.read(job["output"]), b"checked movie")
        self.assertEqual(self.core.one("SELECT project FROM artifacts WHERE name=?", job["output"])["project"], "owner")
        self.plan.assert_not_called()
        self.ace_check.assert_not_called()
        self.ace.assert_not_called()

    def test_one_prompt_studio_produces_a_receipt_after_verified_gpu_handoffs(self):
        prompt = "Create a 30-second sci-fi trailer with custom background music and narration"
        self.submit(mode="chat", option="", autoRoute=True, prompt=prompt)
        events = []
        voice_started = Event()
        self.direct.side_effect = lambda *args: events.append("plan") or self.direction

        def ready(*args):
            self.assertTrue(voice_started.wait(2))
            events.append("video")

        self.ready.side_effect = ready
        score = wav(data=bytes(30*48000*4))

        def generate(*args, **kwargs):
            events.append("ace")
            self.assertTrue(self.core.gpu.status()["busy"])
            self.assertTrue(kwargs["owned"])
            self.assertEqual(self.check.call_count, 5)
            return score

        def record(target, *args, **kwargs):
            events.append("voice")
            self.assertTrue(kwargs["parallel"])
            target.write_bytes(wav())
            voice_started.set()

        def mix(python, voice, music, target, **kwargs):
            events.append("duck")
            self.assertEqual(music.read_bytes(), score)
            target.write_bytes(wav())

        self.ace.side_effect = generate
        self.sound.side_effect = self.create_sound
        with (mock.patch("comfy_runtime.release_render", side_effect=lambda _: events.append("video-free") or True),
              mock.patch("ace_music.released", side_effect=lambda: events.append("ace-free") or True),
              mock.patch("movie_sound.record", side_effect=record),
              mock.patch("movie_edit.mix", side_effect=mix)):
            job = self.run_job()
        self.assertEqual(events, ["plan", "voice", "video", "video-free", "ace", "ace-free", "duck"])
        receipt = job["context"]["movie"]["productionReceipt"]
        self.assertEqual(receipt["shot_plan"], PLAN)
        self.assertEqual(receipt["direction"]["narration"], self.direction["narration"])
        self.assertEqual(receipt["fallback_notes"], [])
        self.assertEqual(Path(receipt["final_mp4"]).read_bytes(), b"checked movie")
        self.assertEqual(set(receipt["stems"]), {"music", "narration", "mix"})
        self.assertEqual(Path(receipt["stems"]["music"]).read_bytes(), score)
        self.assertFalse(self.core.gpu.status()["busy"])

    def test_one_prompt_studio_exports_an_animatic_when_local_services_are_unavailable(self):
        self.submit(prompt="Make a full short video with music and voiceover")
        self.direct.side_effect = ValueError("Planner offline")
        self.ready.side_effect = ValueError("ComfyUI offline")
        self.ace_check.side_effect = ValueError("ACE offline")
        self.voice_check.side_effect = ValueError("TTS unavailable")

        def assemble(python, plan, target, **kwargs):
            self.assertEqual(len(plan["shots"]), 5)
            self.assertIsNone(kwargs["soundtrack"])
            target.write_bytes(b"checked animatic")

        with (mock.patch("comfy_runtime.release_render", return_value=True),
              mock.patch("movie_edit.assemble_animatic", side_effect=assemble)):
            job = self.run_job()
        receipt = job["context"]["movie"]["productionReceipt"]
        self.assertEqual(receipt["picture"], "Storyboard animatic")
        self.assertEqual(len(receipt["fallback_notes"]), 4)
        self.assertEqual(len(receipt["direction"]["narration"]), 3)
        self.assertEqual(receipt["stems"], {})
        self.post.assert_not_called()
        self.ace.assert_not_called()

    def test_studio_exports_animatic_without_a_configured_comfy_root(self):
        self.submit(prompt="Make a full short video with music and voiceover")
        self.comfy_root.side_effect = self.real_comfy_root
        self.ready.side_effect = self.real_comfy_ready
        self.ace_check.side_effect = ValueError("ACE offline")
        self.voice_check.side_effect = ValueError("TTS unavailable")

        def assemble(python, plan, target, **kwargs):
            self.assertEqual(python, Path(sys.executable))
            self.assertEqual(plan, PLAN)
            self.assertIsNone(kwargs["soundtrack"])
            target.write_bytes(b"checked animatic")

        with (mock.patch.dict(os.environ),
              mock.patch("comfy_runtime._probe", side_effect=ConnectionRefusedError),
              mock.patch("comfy_runtime.release_render", return_value=True),
              mock.patch("movie_edit.assemble_animatic", side_effect=assemble) as edit):
            os.environ.pop("RELAY_COMFY_ROOT", None)
            job = self.run_job()
        self.editor_check.assert_called_once_with(Path(sys.executable))
        self.assertEqual(edit.call_count, 2)
        self.assertTrue(edit.call_args_list[0].kwargs["draft"])
        self.assertNotIn("draft", edit.call_args_list[1].kwargs)
        self.post.assert_not_called()
        self.edit.assert_not_called()
        receipt = job["context"]["movie"]["productionReceipt"]
        self.assertEqual(receipt["picture"], "Storyboard animatic")
        self.assertTrue(any("RELAY_COMFY_ROOT" in note for note in receipt["fallback_notes"]))
        self.assertEqual(Path(receipt["final_mp4"]).read_bytes(), b"checked animatic")

    def test_studio_keeps_checked_video_and_score_after_audio_timeout(self):
        self.submit(prompt="Make a full short video with music and voiceover")
        self.voice_check.reset_mock()
        score = wav(data=bytes(30*48000*4))
        self.ace.return_value = score

        def time_out(target, *args, **kwargs):
            target.write_bytes(b"incomplete narration")
            raise TimeoutError("Timed out recording narration")

        def assemble(*args, **kwargs):
            self.assertEqual(kwargs["soundtrack"].read_bytes(), score)
            self.assemble(*args, **kwargs)

        self.edit.side_effect = assemble
        with (mock.patch("comfy_runtime.release_render", return_value=True),
              mock.patch("ace_music.released", return_value=True),
              mock.patch("movie_sound.record",side_effect=time_out)):
            job = self.run_job()
        self.sound.assert_not_called()
        self.edit.assert_called_once()
        receipt = job["context"]["movie"]["productionReceipt"]
        self.assertEqual(receipt["picture"], "Verified ComfyUI footage")
        self.assertEqual(Path(receipt["final_mp4"]).read_bytes(), b"checked movie")
        self.assertEqual(set(receipt["stems"]), {"music"})
        self.assertEqual(Path(receipt["stems"]["music"]).read_bytes(), score)
        self.assertEqual(receipt["direction"]["narration"], self.direction["narration"])
        self.assertEqual(len(receipt["fallback_notes"]), 1)
        self.assertIn("Local narration or audio mixing failed", receipt["fallback_notes"][0])

    def test_studio_stops_before_ace_when_render_memory_cannot_be_verified(self):
        self.submit(prompt="Make a full short video with music and voiceover")
        with mock.patch("comfy_runtime.release_render", return_value=False):
            job = self.run_job("failed")
        self.assertIn("ComfyUI GPU memory release is unverified", job["error"])
        self.ace.assert_not_called()
        self.sound.assert_not_called()
        self.edit.assert_not_called()

    def test_studio_rechecks_the_gpu_release_after_the_last_shot(self):
        self.submit(mode="chat", option="", autoRoute=True,
                    prompt="Make a silent short film about a paper boat. Keep it silent with no music or narration.")
        with mock.patch("comfy_runtime.release_render", side_effect=[False, True]) as release:
            job = self.run_job()
        self.assertEqual(self.check.call_count, 5)
        self.assertEqual(release.call_count, 2)
        self.assertEqual(job["context"]["movie"]["productionReceipt"]["stems"], {})
        self.edit.assert_called_once()
        self.ace.assert_not_called()

    def test_adapt_screenplay_instead_of_rendering_text_verbatim(self):
        with mock.patch("comfy_runtime.default_movie_quality",return_value="ltx"):
            self.submit(option="auto-video", prompt="EXT. SEA - DAY\nA boat.\nINT. CABIN - NIGHT\nA clock.")
        self.assertEqual(self.run_job()["option"], "auto-movie")
        self.assertEqual(self.edit.call_args.kwargs["fps"],24)
        self.direct.assert_called_once()
        self.sound.assert_not_called()
        self.voice_check.assert_not_called()

    def returning_actor(self):
        shots = PLAN["shots"].copy()
        for index in (1, 3):
            shots[index] += " Ada is a sailor in a red coat."
            self.direction["cast"][index] = ["Ada"]
        self.direction["plan"] = dict(PLAN, shots=shots)

    def test_directed_story_reuses_verified_footage_after_local_narration_failure(self):
        self.returning_actor()
        scores = self.install_scores()
        self.submit(prompt="An adventure off the coast.", movieScore="narrated", movieVoice="am_michael")
        self.sound.side_effect = ValueError("narrator unavailable")
        first = self.run_job("failed")
        self.assertIsNone(first["output"])
        self.assertIn("narrator unavailable",first["error"])
        self.voice_check.assert_called_once_with("am_michael")
        self.assertEqual(self.frames, [b"p0", b"p1", b"p2", b"actor-p5", b"p3"])
        self.sound.side_effect = self.narrate
        self.api("action", action="retry", id=self.jid)
        job = self.run_job()
        self.assertEqual((self.direct.call_count, self.still.call_count, self.motion.call_count, len(self.posts)),
                         (1, 4, 5, 9))
        self.assertIn("Adventure score",job["answer"])
        self.assertEqual(self.score,(scores/"adventure.wav").read_bytes())
        self.assertEqual(self.sound.call_args.args[2]["voice"],"am_michael")
        self.assertEqual(self.edit.call_args.kwargs["soundtrack"], self.mix)

    def test_default_local_voice_works_with_fixed_storyboard_and_no_installed_music(self):
        self.submit(movieScore="narrated")
        job = self.run_job()
        self.voice_check.assert_called_once_with("qwen")
        self.assertEqual(job["context"]["movie"]["voice"],"qwen")
        self.assertIsNone(self.score)
        self.assertEqual(self.edit.call_args.kwargs["soundtrack"],self.mix)
        self.assertNotIn("Silent",job["answer"])
        self.direct.assert_not_called()

    def test_ace_score_uses_board_after_checked_shots_and_only_publishes_the_movie(self):
        score = wav(data=bytes(30*48000*4))
        def generate(caption, seconds, lyrics, stopped, stage, *, seed):
            self.assertFalse(stopped())
            self.assertTrue(self.core.gpu.status()["busy"])
            self.assertEqual(self.check.call_count, 5)
            self.release.assert_called_once()
            self.assertIn(PLAN["title"], caption)
            self.assertIn(PLAN["premise"], caption)
            self.assertNotIn(PLAN["shots"][0], caption)
            self.assertEqual((seconds, lyrics), (30, ""))
            self.assertTrue(1 <= seed < 2**31)
            return score
        def assemble(*args, **kwargs):
            self.assertEqual(kwargs["soundtrack"].read_bytes(), score)
            self.assemble(*args, **kwargs)
        self.ace.side_effect = generate
        self.edit.side_effect = assemble
        first = self.submit(movieScore="ace")
        job = self.run_job()
        self.assertEqual(self.submit(movieScore="ace"), first)
        self.assertIn("ACE Music instrumental", job["answer"])
        self.assertEqual(job["context"]["movie"]["aceSeed"], self.ace.call_args.kwargs["seed"])
        self.assertEqual(len(self.core.desk.listing()), 1)
        self.ace_check.assert_called_once()
        self.ace.assert_called_once()
        self.sound.assert_not_called()
        self.voice_check.assert_not_called()

    def test_ace_narration_uses_director_brief_and_allows_short_score_in_thirty_second_mix(self):
        self.install_scores()
        self.ace.return_value = wav(data=bytes(28*48000*4))
        self.sound.side_effect = self.create_sound
        self.submit(prompt="An adventure off the coast.", movieScore="ace-narrated", movieVoice="am_michael")
        def read_track(path, samples, *, full=False):
            self.assertEqual(samples, 30*48000)
            if Path(path).name == "soundtrack.wav":
                self.assertEqual(Path(path).read_bytes(), self.ace.return_value)
                self.assertFalse(full)
            return np.zeros((2, samples), dtype=np.float32)
        def assemble(*args, **kwargs):
            self.assertEqual(movie_edit.validate_wav(kwargs["soundtrack"].read_bytes()), 30)
            self.assemble(*args, **kwargs)
        self.edit.side_effect = assemble
        with (mock.patch("movie_sound.record", side_effect=lambda dest,*a,**kw: dest.write_bytes(wav())),
              mock.patch("movie_edit._run", side_effect=lambda python, req, stopped: movie_edit._worker(req)),
              mock.patch.object(movie_edit, "np", np, create=True),
              mock.patch("movie_edit._sound", side_effect=read_track) as read,
              mock.patch("movie_edit._mixdown", side_effect=lambda voice, score: score)):
            job = self.run_job()
        self.assertEqual(read.call_count, 2)
        self.voice_check.assert_called_once_with("am_michael")
        caption, seconds, lyrics = self.ace.call_args.args[:3]
        self.assertIn(self.direction["music"], caption)
        self.assertNotIn(self.direction["narration"][0], caption)
        self.assertEqual((seconds, lyrics), (30, ""))
        self.assertNotIn("localScore", job["context"]["movie"])
        self.assertIn("Michael narration + ACE Music instrumental", job["answer"])
        self.assertEqual(self.edit.call_args.kwargs["soundtrack"].name, "mix.wav")

    def test_ace_rejects_conflicting_audio_and_missing_setup_before_render(self):
        name = self.core.upload("custom.wav", wav(), "owner")
        for choice in ("ace", "ace-narrated"):
            with self.subTest(choice=choice), self.assertRaisesRegex(ValueError, "attached soundtrack"):
                self.submit(files=[name], movieScore=choice)
        with self.assertRaises(ValueError):
            self.submit(movieScore="ace", movieVoice="am_michael")
        self.ace_check.side_effect = ValueError("ACE Music missing")
        self.submit(movieScore="ace-narrated", prompt="An adventure off the coast.")
        self.assertIn("ACE Music missing", self.run_job("failed")["error"])
        self.post.assert_not_called()
        self.ace.assert_not_called()
        self.sound.assert_not_called()

    def test_ace_invalid_short_and_failed_audio_retry_with_same_seed_and_shots(self):
        self.ace.side_effect = [b"invalid", wav(data=bytes(28*48000*4-4)),
                                ValueError("ACE Music failed"), wav(data=bytes(30*48000*4))]
        self.submit(movieScore="ace")
        for message in ("WAV", "28 seconds", "ACE Music failed"):
            job = self.run_job("failed")
            self.assertIn(message, job["error"])
            self.assertFalse(self.core.desk.listing())
            self.edit.assert_not_called()
            self.api("action", action="retry", id=self.jid)
        self.run_job()
        self.assertEqual(len({call.kwargs["seed"] for call in self.ace.call_args_list}), 1)
        self.assertEqual((len(self.posts), len(self.polls)), (5, 20))

    def test_ace_stop_during_generation_blocks_narration_and_publication(self):
        def cancel(caption, seconds, lyrics, stopped, stage, *, seed):
            self.api("action", action="cancel", id=self.jid)
            self.assertTrue(stopped())
            return wav(data=bytes(30*48000*4))
        self.ace.side_effect = cancel
        self.submit(movieScore="ace-narrated")
        self.run_job("cancelled")
        self.sound.assert_not_called()
        self.edit.assert_not_called()
        self.assertFalse(self.core.desk.listing())

    def test_only_local_narration_accepts_a_listed_voice(self):
        for data in (dict(movieScore="sound"),dict(movieVoice="qwen"),
                     dict(movieScore="silent",movieVoice="am_adam"),
                     dict(movieScore="narrated",movieVoice="../other"),
                     dict(option="auto-video",prompt="One bird flies.",movieVoice="af_heart")):
            with self.subTest(data=data),self.assertRaises(ValueError):
                self.submit(**data)
        for i,voice in enumerate(("qwen","am_michael","am_adam","af_heart")):
            self.submit(requestId=str(i)*32,movieScore="narrated",movieVoice=voice)
            self.assertEqual(self.core.job(self.jid)["context"]["movieVoice"],voice)

    def test_local_narrator_cannot_replace_uploaded_audio_or_render_with_missing_voice(self):
        name = self.core.upload("custom.wav", wav(), "owner")
        with self.assertRaisesRegex(ValueError,"attached soundtrack"):
            self.submit(movieScore="narrated", files=[name], prompt="One day at sea.")
        self.voice_check.side_effect = ValueError("voice missing")
        self.submit(movieScore="narrated", prompt="One day at sea.")
        self.assertIn("voice missing",self.run_job("failed")["error"])
        self.still.assert_not_called()
        self.sound.assert_not_called()
        self.post.assert_not_called()

    def test_retry_rejects_changes_to_the_saved_narrator(self):
        self.voice_check.side_effect = ValueError("model missing")
        self.submit(movieScore="narrated",movieVoice="af_heart")
        meta = self.run_job("failed")["context"]
        self.assertEqual(meta["movie"]["voice"],"af_heart")
        self.core.update(self.jid,context=json.dumps(dict(meta,movieVoice="am_adam")))
        self.voice_check.side_effect = None
        self.api("action",action="retry",id=self.jid)
        self.assertIn("changed",self.run_job("failed")["error"])
        self.voice_check.assert_called_once_with("af_heart")
        self.post.assert_not_called()

    def test_legacy_online_request_stops_before_render_or_narration(self):
        self.submit()
        meta = self.core.job(self.jid)["context"]
        self.core.update(self.jid,context=json.dumps(dict(meta,movieSound=True)))
        self.run_job("failed")
        self.voice_check.assert_not_called()
        self.sound.assert_not_called()
        self.post.assert_not_called()

    def test_quality_is_movie_only_and_cannot_change_for_reused_shots(self):
        with self.assertRaises(ValueError):
            self.submit(option="auto-video",prompt="A blue bird flies.",movieQuality="wan")
        for quality in (None,"","sd","ltx-2","WAN",24):
            with self.subTest(quality=quality),self.assertRaises(ValueError):
                self.submit(movieQuality=quality)
        first = self.submit(movieQuality="wan-full")
        job = self.run_job()
        self.assertEqual(job["context"]["movieQuality"],"wan-full")
        self.assertEqual([r["context"]["movieQuality"] for r in self.requests],["wan-full"]*5)
        self.assertEqual(self.edit.call_args.kwargs["fps"],16)
        self.ltx.assert_not_called()
        for quality in ("wan","ltx"):
            with self.subTest(quality=quality),self.assertRaisesRegex(ValueError,"same video quality"):
                self.submit(requestId="b"*32,topic=first["topic"],reuseMovie=first["id"],movieQuality=quality)
        self.submit(requestId="b"*32,topic=first["topic"],reuseMovie=first["id"],movieQuality="wan-full")
        self.run_job()
        self.assertEqual((len(self.posts),len(self.polls)),(5,10))

    def test_default_ltx_stays_pinned_through_replay_and_uses_24_fps(self):
        with mock.patch("comfy_runtime.default_movie_quality",return_value="ltx") as detect:
            first = self.submit()
            self.assertEqual(self.core.job(first["id"])["context"]["movieQuality"],"ltx")
            detect.return_value = ""
            self.assertEqual(self.submit(),first)
            detect.assert_called_once()
        self.assertIn("LTX-2.3",self.run_job()["answer"])
        self.assertEqual(self.edit.call_args.kwargs["fps"],24)
        self.submit(requestId="b"*32,topic=first["topic"],reuseMovie=first["id"])
        self.assertEqual(self.core.job(self.jid)["context"]["movieQuality"],"ltx")

    def test_explicit_standard_and_reuse_keep_legacy_wan_when_ltx_installed(self):
        with mock.patch("comfy_runtime.default_movie_quality",return_value="ltx") as detect:
            first = self.submit(movieQuality="standard")
            job = self.run_job()
            self.assertNotIn("movieQuality",job["context"])
            self.assertEqual(self.edit.call_args.kwargs["fps"],16)
            self.submit(requestId="b"*32,topic=first["topic"],reuseMovie=first["id"])
            self.assertNotIn("movieQuality",self.run_job()["context"])
            self.assertEqual(len(self.posts),5)
            detect.assert_not_called()
            self.ltx.assert_not_called()

    def test_wan_uses_selected_quality_for_every_generated_reference_and_motion(self):
        self.submit(prompt="An adventure off the coast.",movieQuality="wan")
        self.run_job()
        for worker in (self.still,self.motion):
            self.assertEqual([call.kwargs["quality"] for call in worker.call_args_list],["wan"]*5)
        self.assertEqual([call.kwargs["fps"] for call in self.check.call_args_list],[16]*5)
        self.assertTrue(all(call.kwargs["native"] for call in self.check.call_args_list))
        self.assertEqual(self.edit.call_args.kwargs["fps"],16)
        self.ltx.assert_not_called()

    def test_missing_ltx_models_stop_before_any_images_or_video(self):
        self.ltx.side_effect = ValueError("LTX model missing")
        self.submit(movieQuality="ltx")
        self.assertIn("LTX model missing",self.run_job("failed")["error"])
        self.ready.assert_called_once()
        self.request.assert_called_once_with("/object_info",timeout=20)
        self.ltx.assert_called_once_with(self.request.return_value)
        self.still.assert_not_called()
        self.post.assert_not_called()

    def test_ltx_clock_reaches_receipts_continuity_review_and_final_cut(self):
        self.returning_actor()
        self.submit(prompt="An adventure off the coast.",movieQuality="ltx")
        self.assertIn("24 fps",self.run_job()["answer"])
        self.ltx.assert_called_once_with(self.request.return_value)
        self.assertEqual([call.kwargs["quality"] for call in self.still.call_args_list],["ltx"]*4)
        self.assertEqual([call.kwargs["quality"] for call in self.motion.call_args_list],["ltx"]*5)
        self.assertEqual([call.kwargs["fps"] for call in self.poll.call_args_list if call.kwargs["video"]],[24]*5)
        self.assertEqual(self.continue_frame.call_args.kwargs["fps"],24)
        self.assertEqual([call.kwargs["fps"] for call in self.check.call_args_list],[24]*5)
        self.assertEqual(self.edit.call_args.kwargs["fps"],24)

    def test_ltx_revision_generates_only_the_changed_reference_and_video(self):
        first = self.submit(movieQuality="ltx")
        self.run_job()
        self.assertEqual((self.still.call_count,self.motion.call_count,len(self.posts)),(5,5,10))
        revised = PROMPT.replace(PLAN["shots"][2],"Waves crash against the harbor wall at sunrise.")
        self.submit(requestId="b"*32,topic=first["topic"],reuseMovie=first["id"],
                    prompt=revised,movieQuality="ltx")

        def assemble(python, shots, title, path, **kwargs):
            self.assertEqual([s.read_bytes() for s in shots],[b"p5",b"p6",b"p11",b"p8",b"p9"])
            self.assertEqual(kwargs["fps"],24)
            path.write_bytes(b"revised movie")

        self.edit.side_effect = assemble
        self.run_job()
        self.assertEqual((self.still.call_count,self.motion.call_count,len(self.posts)),(6,6,12))
        self.assertEqual(self.frames[-1],b"p10")

    def test_unknown_still_submission_cannot_be_reissued(self):
        self.post.side_effect = None
        self.post.return_value = comfy_receipts.Receipt("unresolved",None,"unknown")
        self.submit(prompt="A boat in a storm")
        self.run_job("failed")
        with self.assertRaisesRegex(ValueError, "not confirmed"):
            self.api("action", action="retry", id=self.jid)
        self.motion.assert_not_called()
        self.post.assert_called_once()

    @mock.patch("comfy_runtime.default_movie_quality",return_value="ltx")
    def test_default_single_shot_and_explicit_short_preview(self,detect):
        for i, value in enumerate(({}, dict(videoSeconds=1), dict(videoSeconds=10))):
            self.submit(option="auto-video", prompt="A bird crossing the river", requestId=str(i)*32, **value)
            self.assertEqual(self.core.job(self.jid)["context"]["videoSeconds"], (5,1,10)[i])
        detect.assert_not_called()

    def test_binding_a_reference_to_selected_shots_only(self):
        name = self.core.upload("still.png", PNG, "owner")
        self.submit(files=[name], shotFrames=["",name,"",name,""])
        self.run_job()
        self.assertEqual([r["option"] for r in self.requests], ["auto-video","auto-animate"]*2+["auto-video"])
        self.assertEqual(self.requests[1]["context"]["initialFrame"],sha256(PNG).hexdigest())

    def test_reject_unbound_or_changed_inputs_and_invalid_plans(self):
        name = self.core.upload("still.png", PNG, "owner")
        for data in [dict(files=[name],shotFrames=[""]*5),dict(shotFrames=[name]*5),dict(shotFrames=[""]*4),
                     dict(prompt=PROMPT.split("Shot 5:")[0]),dict(videoSeconds=1)]:
            with self.assertRaises(ValueError):
                self.submit(**data)
        self.submit(files=[name], shotFrames=[name]*5)
        (self.core.desk.files/name).write_bytes(b"changed")
        self.run_job("failed")
        self.post.assert_not_called()

    def test_stop_after_ack_then_resume_from_original_id(self):
        def stop(port, body):
            result = self.send(port, body)
            self.api("action", action="cancel", id=self.jid)
            return result
        self.post.side_effect = stop
        self.submit()
        self.run_job("cancelled")
        self.poll.assert_not_called()
        self.post.side_effect = self.send
        self.api("action", action="retry", id=self.jid)
        self.run_job()
        self.assertEqual((len(self.posts), len(self.polls)), (5, 5))

    def test_resume_after_restarting_editor_never_resubmits(self):
        self.submit()
        self.edit.side_effect = ValueError("codec unavailable")
        self.run_job("failed")
        self.assertFalse(self.core.desk.listing())
        self.core.close()
        self.core = Relay(self.root, ScriptedStudio())
        self.edit.side_effect = self.assemble
        self.api("action", action="retry", id=self.jid)
        self.run_job()
        self.assertEqual((len(self.posts), len(self.polls)), (5, 10))

    def test_unknown_ack_never_resubmits(self):
        self.post.side_effect = None
        self.post.return_value = comfy_receipts.Receipt("unresolved",None,"unknown")
        self.submit()
        self.run_job("failed")
        with self.assertRaisesRegex(ValueError,"not confirmed"):
            self.api("action", action="retry",id=self.jid)
        self.post.assert_called_once()
        self.poll.assert_not_called()

    def test_invalid_shot_stops_before_next_submission(self):
        self.check.side_effect = ValueError("This shot looks frozen.")
        self.submit()
        self.assertIn("frozen",self.run_job("failed")["error"])
        self.post.assert_called_once()
        self.edit.assert_not_called()

    def test_wrong_graph_rejected_before_edit(self):
        def wrong(pid, **kwargs):
            from dataclasses import replace
            result = self.receive(pid, **kwargs)
            return replace(result, image=replace(result.image, graph_hash="0"*64))
        self.poll.side_effect = wrong
        self.submit()
        self.run_job("failed")
        self.post.assert_called_once()
        self.edit.assert_not_called()

    def test_no_replace_of_existing_movie(self):
        self.submit()
        dest = self.core.desk.files / f"Relay-render-{self.jid}.mp4"
        dest.write_bytes(b"unrelated")
        self.run_job("failed")
        self.assertEqual(dest.read_bytes(), b"unrelated")

    def test_owner_only_and_original_session_only(self):
        with self.assertRaises(ValueError):
            self.core.submit(dict(mode="comfy", option="auto-movie", prompt=PROMPT), paired={"id":"phone"})
        self.submit()
        self.core.sql("DELETE FROM sessions WHERE id=?", self.owner["id"])
        self.run_job("failed")
        self.post.assert_not_called()


    def install_scores(self):
        root = self.core.desk.root/"MovieScores"
        root.mkdir()
        for value,name in enumerate(("suspense","adventure","drama"),start=10):
            (root/(name+".wav")).write_bytes(wav(data=bytes([value])*48))
        return root

    def test_local_score_auto_selection_and_override(self):
        self.install_scores()
        self.assertEqual(films.score_choices(self.core), ["suspense","adventure","drama"])
        for prompt,expected in (("A thriller in winter","suspense"),("An adventure","adventure"),
                                ("A quiet dinner","drama")):
            choice=films.soundtrack_choice(self.core,prompt,None,None)
            self.assertEqual(choice["movieScore"],expected)
        self.assertEqual(films.soundtrack_choice(self.core,"No music",None,None),{})
        self.assertEqual(films.soundtrack_choice(self.core,"Thriller","silent",None),{})
        self.assertEqual(films.soundtrack_choice(self.core,"Adventure",None,"my.wav"),{})
        with self.assertRaises(ValueError):
            self.submit(movieScore="../other")
        self.submit(movieScore="suspense")
        self.assertIn("Suspense score",self.run_job()["answer"])
        self.assertIsNotNone(self.edit.call_args.kwargs["soundtrack"])

    def test_score_change_fails_before_render(self):
        root=self.install_scores()
        self.submit(movieScore="drama")
        (root/"drama.wav").write_bytes(wav(data=bytes([9])*48))
        self.run_job("failed")
        self.post.assert_not_called()

    def test_wav_upload_validates_and_supports_chat_and_movie(self):
        with self.assertRaises(ValueError):
            self.core.upload("bad.wav", b"bad", "owner")
        name=self.core.upload("custom.wav",wav(data=bytes([5])*48),"owner")
        with self.assertRaisesRegex(ValueError, "Attach WAV in Chat"):
            self.api("submit",mode="agent",prompt="What is this?",files=[name])
        chat=self.api("submit",mode="chat",prompt="What is this?",files=[name])
        self.assertEqual(self.core.job(chat["id"])["files"], [name])
        self.api("action",action="cancel",id=chat["id"])
        self.submit(files=[name])
        self.assertIn("Attached soundtrack",self.run_job()["answer"])

    def test_interrupted_before_rename_reassembles_without_duplicate_posts(self):
        self.submit()
        with mock.patch("operations._publish",side_effect=OSError("interrupted")):
            self.run_job("failed")
        self.api("action",action="retry",id=self.jid)
        self.run_job()
        self.assertEqual((self.edit.call_count,len(self.posts)), (2,5))

    def test_interrupted_after_rename_recovers_only_bound_file(self):
        self.submit()
        with mock.patch.object(self.core,"register_artifact",side_effect=OSError("interrupted")):
            self.run_job("failed")
        self.api("action",action="retry",id=self.jid)
        self.run_job()
        self.assertEqual((self.edit.call_count,len(self.posts),len(self.polls)), (1,5,5))


    def test_copy_reuse_and_montage_submit_only_one_new_shot(self):
        first = self.submit()
        self.run_job()
        row = self.core.thread_data(first["topic"], self.owner)[0]
        self.assertEqual(row["storyboard"], PROMPT)
        self.assertNotIn("storyboard",self.core.thread_data(first["topic"])[0])
        longer = PROMPT+"\nShot 6: Wide view from a ferry pulling away from the shore."
        self.assertEqual(len(movie_plan.storyboard(longer)["shots"]),6)
        with self.assertRaises(ValueError):
            self.submit(requestId="b"*32,reuseMovie=first["id"])
        self.submit(requestId="b"*32,topic=first["topic"],reuseMovie=first["id"],prompt=longer)
        second=self.run_job()
        self.assertIn("6 shots",second["answer"])
        self.assertEqual(len(self.posts),6)
        self.assertEqual(len(self.polls),11)
        self.assertEqual(len(self.edit.call_args.args[1]),6)

    def test_short_followup_uses_only_the_previous_private_chat(self):
        prior=self.api("submit",mode="chat",prompt="A fishing village and a lighthouse.")
        self.core.update(prior["id"],state="done",answer="The lighthouse keeper loses her map.")
        self.submit(topic=prior["topic"],prompt="Make a movie clip from that story.")
        self.run_job()
        self.assertIn("lighthouse keeper",self.direct.call_args.args[1]["prompt"])
        with self.assertRaisesRegex(ValueError,"Paste"):
            self.submit(prompt="Make a movie clip from that story.",requestId="d"*32)
