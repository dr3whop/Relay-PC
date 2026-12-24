"""Personal movie jobs use disposable profiles, simulated ComfyUI and a fake codec worker."""
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import comfy_receipts
import movie_jobs as films
import movie_plan
from tests.test_movie_edit import wav
from relay import Relay
from test_access import ScriptedStudio
from tests.test_comfy_jobs import PNG


PLAN = dict(title="Night Passage", premise="A courier has only one night to deliver the letter.",
            shots=[f"Tracking shot along the waterfront past pier number {i} in rain." for i in range(5)])
PROMPT = "Title: " + PLAN["title"] + "\nPremise: " + PLAN["premise"] + "\n" + "\n".join(
    f"Shot {i+1}: {s}" for i, s in enumerate(PLAN["shots"]))


class MovieJobTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="0", RELAY_COMFY_AUTO_PORT="8197"))
        self.root = Path(self.enterContext(TemporaryDirectory()))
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
        self.connect = self.enterContext(mock.patch("movie_sound.preflight"))
        self.sound = self.enterContext(mock.patch("movie_sound.create", return_value=self.root / "mix.wav"))
        self.enterContext(mock.patch("comfy_runtime.root", return_value=self.root))
        self.enterContext(mock.patch("comfy_runtime.interpreter", return_value=self.root/"python.exe"))
        self.enterContext(mock.patch("comfy_runtime.prepare", side_effect=self.prepare))
        self.post = self.enterContext(mock.patch("comfy_jobs._post", side_effect=self.send))
        self.poll = self.enterContext(mock.patch("comfy_receipts.poll", side_effect=self.receive))
        self.enterContext(mock.patch("movie_edit.preflight"))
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

    def make_still(self, core, prompt, guard, stage, stopped):
        guard()
        i = len(self.posts)
        return {"90":{"class_type":"SaveImage", "inputs":{"index":i}}}, i

    def make_motion(self, core, prompt, data, guard, stage, stopped):
        guard()
        self.frames.append(data)
        i = len(self.posts)
        return {"90":{"class_type":"SaveVideo", "inputs":{"index":i}}}, i

    def assemble(self, python, shots, title, path, **kwargs):
        self.assertEqual(title, PLAN["title"])
        start = self.still.call_count
        self.assertEqual([s.read_bytes() for s in shots], [f"p{i+start}".encode() for i in range(len(shots))])
        path.write_bytes(b"checked movie")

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

    def test_adapt_screenplay_instead_of_rendering_text_verbatim(self):
        self.submit(option="auto-video", prompt="EXT. SEA - DAY\nA boat.\nINT. CABIN - NIGHT\nA clock.")
        self.assertEqual(self.run_job()["option"], "auto-movie")
        self.direct.assert_called_once()
        self.sound.assert_not_called()
        self.connect.assert_not_called()

    def test_directed_story_reuses_actual_footage_and_sound_after_reconnect(self):
        shots = PLAN["shots"].copy()
        for index in (1, 3):
            shots[index] += " Ada is a sailor in a red coat."
            self.direction["cast"][index] = ["Ada"]
        self.direction["plan"] = dict(PLAN, shots=shots)
        self.submit(prompt="An adventure off the coast.", movieScore="sound")
        self.sound.side_effect = ValueError("sound unavailable")
        first = self.run_job("failed")
        self.assertIsNone(first["output"])
        self.assertEqual(self.frames, [b"p0", b"p1", b"p2", b"actor-p5", b"p3"])
        self.sound.side_effect = None
        self.api("action", action="retry", id=self.jid)
        job = self.run_job()
        self.assertEqual((self.direct.call_count, self.still.call_count, self.motion.call_count, len(self.posts)),
                         (1, 4, 5, 9))
        self.assertIn("Original narration and music", job["answer"])
        self.assertEqual(self.edit.call_args.kwargs["soundtrack"], self.sound.return_value)
        self.assertEqual(self.sound.call_args.kwargs["archive"], self.root/"MovieAudio"/self.jid)

    def test_sound_requires_story_and_stops_before_gpu_when_missing(self):
        with self.assertRaisesRegex(ValueError,"fixed storyboard"):
            self.submit(movieScore="sound")
        name = self.core.upload("custom.wav", wav(), "owner")
        with self.assertRaisesRegex(ValueError,"attached soundtrack"):
            self.submit(movieScore="sound", files=[name], prompt="One day at sea.")
        self.connect.side_effect = ValueError("Sound missing")
        self.submit(movieScore="sound", prompt="One day at sea.")
        self.run_job("failed")
        self.still.assert_not_called()
        self.sound.assert_not_called()

    def test_unknown_still_submission_cannot_be_reissued(self):
        self.post.side_effect = None
        self.post.return_value = comfy_receipts.Receipt("unresolved",None,"unknown")
        self.submit(prompt="A boat in a storm")
        self.run_job("failed")
        with self.assertRaisesRegex(ValueError, "not confirmed"):
            self.api("action", action="retry", id=self.jid)
        self.motion.assert_not_called()
        self.post.assert_called_once()

    def test_default_single_shot_and_explicit_short_preview(self):
        for i, value in enumerate(({}, dict(videoSeconds=1), dict(videoSeconds=10))):
            self.submit(option="auto-video", prompt="A bird crossing the river", requestId=str(i)*32, **value)
            self.assertEqual(self.core.job(self.jid)["context"]["videoSeconds"], (5,1,10)[i])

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
        for name in ["suspense","adventure","drama"]:
            (root/(name+".wav")).write_bytes(wav(data=bytes([7])*48))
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

    def test_upload_checks_and_movie_only(self):
        with self.assertRaises(ValueError):
            self.core.upload("bad.wav", b"bad", "owner")
        name=self.core.upload("custom.wav",wav(data=bytes([5])*48),"owner")
        with self.assertRaises(ValueError):
            self.api("submit",mode="chat",prompt="What is this?",files=[name])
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
