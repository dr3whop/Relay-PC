"""Use only disposable profiles, an in-process browser API and silent WAV fixtures."""
from hashlib import sha256
import os
from unittest import TestCase, mock

import operations
from desk import SIZES
from tests import test_project_boundaries as boundaries
from tests.test_movie_edit import wav


class StyleTagTests(TestCase):
    def test_style_tags_need_tempo_and_no_directive(self):
        from music_jobs import style_tags_only

        brief = "Warm acoustic country-rock, 96 BPM, fingerpicked acoustic guitar"
        self.assertTrue(style_tags_only(brief + "..."))
        self.assertTrue(style_tags_only("Soft electronic, 128bpm, hollow synths, light drums"))
        for request in (f"Generate an original track, {brief}",
                        f"Write lyrics for {brief}", f"Refine this style: {brief}",
                        f"{brief}, add drums", f"{brief}?", brief.replace("96 BPM", "steady tempo")):
            with self.subTest(request=request):
                self.assertFalse(style_tags_only(request))


class MusicTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="0"))
        self.client = boundaries.ProjectBoundaryTests()
        self.addCleanup(self.client.doCleanups)
        self.client.setUp()
        self.api, self.core = self.client.api, self.client.r
        self.core.persist("model", "")
        self.ready = self.enterContext(mock.patch("ace_music.preflight"))
        self.release = self.enterContext(mock.patch("comfy_runtime.release_idle"))
        self.enterContext(mock.patch("ace_music.available", return_value=False))
        self.generate = self.enterContext(mock.patch("ace_music.generate", return_value=wav(data=bytes(192000*5))))
        self.data = dict(mode="music", prompt="Quiet piano", requestId="1"*32)

    def submit(self, **kw):
        return self.api("pc", "submit", **dict(self.data, **kw))

    def run_job(self, req, state="done"):
        self.assertTrue(self.core.process_one())
        job = self.core.job(req["id"])
        self.assertEqual(job["state"], state, job["error"])
        self.assertFalse(self.core.gpu.status()["busy"])
        return job

    def test_style_only_prompt_asks_for_intent_without_running_route_or_ace(self):
        brief = "Warm acoustic country-rock, 96 BPM, fingerpicked acoustic guitar"
        with mock.patch("orchestrator._semantic_utility") as route:
            req = self.api("pc", "submit", mode="chat", autoRoute=True, prompt=brief)
            route.assert_not_called()
        job = self.run_job(req)
        self.assertIn("write lyrics, or refine this prompt?", job["answer"])
        self.assertEqual(job["context"]["toolResult"], "music_style")
        self.assertFalse(job["output"])
        self.generate.assert_not_called()

    def test_generate_with_lyrics_without_chat_model_and_replay_request(self):
        lyrics = "[Verse]\nTest line"
        def generate(caption, seconds, words, stopped, stage, **kw):
            self.assertEqual((caption, seconds, words), ("Quiet piano", 5, lyrics))
            self.assertTrue(self.core.gpu.status()["busy"])
            self.release.assert_called_once()
            self.assertFalse(stopped() or self.core.lock._is_owned())
            return self.generate.return_value
        self.generate.side_effect = generate
        req = self.submit(musicLyrics=lyrics, musicSeconds=5)
        self.assertEqual(req, self.submit(musicLyrics=lyrics, musicSeconds=5))
        self.submit(musicSeconds=6, expected=400)
        job = self.run_job(req)
        self.assertEqual(job["output"], "Relay-music-"+req["id"]+".wav")
        self.assertIn("ACE Music", job["answer"])
        self.assertFalse(self.client.model.requests)
        self.assertTrue(self.core.pc_only(req["topic"]))
        self.assertEqual(self.api("pc", "download", name=job["output"]), self.generate.return_value)
        self.api("first", "download", name=job["output"], expected=400)
        self.api("first", "thread", topic=req["topic"], expected=400)
        self.assertNotIn(lyrics, str(self.api("pc", "thread", topic=req["topic"])))
        self.assertEqual(req, self.submit(musicLyrics=lyrics, musicSeconds=5))
        self.assertFalse(self.core.process_one())
        self.generate.assert_called_once()

    def test_song_form_keeps_lyrics_in_all_three_entry_paths(self):
        words = "[Verse]\nThe orange boat still floats\n[Chorus]\nCarry it home"
        prompt = f"Sound: Quiet piano\nLyrics:\n{words}"
        for index, fields in enumerate(({"mode": "music"},
                                         dict(mode="chat", option="", due=0, files=[], links=[], targets=[]),
                                         {"mode": "chat", "autoRoute": True}), 2):
            with self.subTest(fields=fields):
                sent = dict(fields, prompt=prompt, requestId=str(index)*32)
                req = self.api("pc", "submit", **sent)
                job = self.run_job(req)
                self.assertEqual(job["mode"], "music")
                self.assertEqual(job["prompt"], "Quiet piano")
                self.assertEqual(job["context"]["music"]["lyrics"], words)
                self.assertEqual(req, self.api("pc", "submit", **sent))
                self.assertEqual(self.generate.call_args.args[:3], ("Quiet piano", 30, words))

    def test_lyrics_follow_the_adjacent_song_and_keep_style_and_duration(self):
        first = self.submit(musicSeconds=13)
        self.run_job(first)
        words = "[Verse]\nA green umbrella in the rain"
        followup = dict(mode="chat", autoRoute=True, topic=first["topic"],
                        requestId="7"*32, prompt=words)
        req = self.api("pc", "submit", **followup)
        self.run_job(req)
        self.assertEqual(self.generate.call_args.args[:3], ("Quiet piano", 13, words))
        self.assertEqual(req, self.api("pc", "submit", **followup))

    def test_only_registered_music_may_exceed_upload_limit_and_download_checks_digest(self):
        raw = wav(data=bytes(192000*45))
        self.assertGreater(len(raw), SIZES)
        self.generate.return_value = raw
        req = self.submit(musicSeconds=45)
        name = self.run_job(req)["output"]
        saved = self.api("pc", "home")["files"][0]
        self.assertEqual(saved["name"], name)
        self.assertEqual(self.api("pc", "download", name=name), raw)
        with self.assertRaises(ValueError):
            self.core.upload("same.wav", raw, "owner")
        fake = "Relay-music-"+"2"*24+".wav"
        (self.core.desk.files/fake).write_bytes(raw)
        self.api("pc", "download", name=fake, expected=400)
        path = self.core.desk.files/name
        path.write_bytes(wav())
        self.api("pc", "download", name=name, expected=400)
        self.api("pc", "download", name=name.upper(), expected=400)
        self.api("pc", "delete_media", name=name, version=saved["mediaVersion"], expected=400)
        path.write_bytes(raw)
        saved = next(f for f in self.api("pc", "home")["files"] if f["name"]==name)
        self.api("pc", "delete_media", name=name, version=saved["mediaVersion"])
        self.assertFalse(path.exists())
        self.assertFalse(self.core.job(req["id"])["output"])

    def test_reject_unsupported_requests_and_other_sessions(self):
        self.api("first", "submit", **self.data, expected=400)
        with self.assertRaises(ValueError):
            self.core.submit(self.data)
        for data in (dict(musicSeconds=True), dict(musicSeconds=4), dict(musicSeconds=601),
                     dict(musicSeconds="10"), dict(musicLyrics=["line"]), dict(musicLyrics="a"*6001),
                     dict(prompt="a"*2001), dict(prompt="x\u0000y"), dict(musicLyrics="\udfff"),
                     dict(links=["topic"]), dict(files=["music.wav"]), dict(targets=["item"]),
                     dict(due=1), dict(option="other"), dict(branch="x"), dict(movieScore="ace"),
                     dict(mode="chat", musicSeconds=30)):
            with self.subTest(keys=data.keys()):
                self.submit(**data, expected=400)
        self.core.offline = True
        self.submit(expected=400)
        self.core.offline = False
        self.api("pc", "spaces", op="create", name="Separate", version=0)
        self.submit(expected=400)
        self.generate.assert_not_called()
        self.assertFalse(self.core.process_one())

    def test_missing_service_then_original_session_retries_with_instrumental_defaults(self):
        self.ready.side_effect = ValueError("ACE Music unavailable.")
        req = self.submit()
        self.assertIn("unavailable", self.run_job(req, "failed")["error"])
        self.generate.assert_not_called()
        self.release.assert_not_called()
        self.ready.side_effect = None
        other = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        self.assertNotIn("canRetryMusic", self.core.thread_data(req["topic"], other)[0])
        self.assertTrue(self.core.thread_data(req["topic"], {"id":self.client.actors["pc"]})[0]["canRetryMusic"])
        with self.assertRaises(ValueError):
            self.core.dispatch("action", dict(action="retry", id=req["id"]), "desktop", other)
        self.assertEqual(self.api("pc", "action", action="retry", id=req["id"]), req)
        self.run_job(req)
        self.assertEqual(self.generate.call_args.args[:3], ("Quiet piano", 30, ""))

    def test_cancel_during_generation_cannot_publish_even_when_backend_returns_audio(self):
        req = self.submit()
        def cancel(caption, seconds, words, stopped, stage, **kw):
            with self.core.lock:
                self.core.cancel_task(req["id"])
            self.assertTrue(stopped())
            return self.generate.return_value
        self.generate.side_effect = cancel
        self.run_job(req, "cancelled")
        self.assertFalse(list(self.core.desk.files.iterdir()))

    def test_project_switch_before_generation_and_session_loss_during_generation(self):
        req = self.submit()
        self.api("pc", "spaces", op="create", name="Separate", version=0)
        self.run_job(req, "failed")
        self.generate.assert_not_called()
        self.api("pc", "spaces", op="select", project="owner", version=1)
        session = dict(id=self.client.actors["pc"], _version=2)
        self.core.dispatch("action", dict(action="retry", id=req["id"]), "desktop", session)
        def expire(*args, **kw):
            self.core.sql("DELETE FROM sessions WHERE id=?", session["id"])
            return self.generate.return_value
        self.generate.side_effect = expire
        self.run_job(req, "failed")
        self.generate.assert_called_once()
        self.assertFalse(self.core.desk.listing())

    def test_recover_after_interrupted_rename_without_duplicate_generation(self):
        req = self.submit()
        publish = operations._publish
        def interrupted(temp, target):
            publish(temp, target)
            raise OSError("interrupted")
        with mock.patch("operations._publish", side_effect=interrupted):
            self.run_job(req, "failed")
        self.api("pc", "action", action="retry", id=req["id"])
        job = self.run_job(req)
        record = self.core.one("SELECT sha256 FROM artifacts WHERE name=?", job["output"])
        self.assertEqual(record["sha256"], sha256(self.generate.return_value).hexdigest())
        self.generate.assert_called_once()

    def test_existing_file_is_never_overwritten(self):
        req = self.submit()
        path = self.core.desk.files / ("Relay-music-"+req["id"]+".wav")
        path.write_bytes(b"untouched")
        self.run_job(req, "failed")
        self.assertEqual(path.read_bytes(), b"untouched")
        self.generate.assert_not_called()

    def test_missing_or_malformed_result_and_quota_failure_leave_no_temporary_files(self):
        req = self.submit()
        self.generate.return_value = b"broken"
        self.assertIn("WAV", self.run_job(req, "failed")["error"])
        self.api("pc", "action", action="retry", id=req["id"])
        self.generate.return_value = wav()
        with mock.patch.object(self.core.desk, "listing", return_value=[dict(size=512*1024*1024)]):
            self.assertIn("room", self.run_job(req, "failed")["error"])
        self.assertFalse(list(self.core.desk.files.iterdir()))

    def test_readiness_is_only_probed_in_personal_windows(self):
        with mock.patch("relay.sys", platform="win32"), mock.patch("ace_music.available", return_value=True) as ready:
            self.assertTrue(self.api("pc", "home")["aceMusic"])
            self.assertFalse(self.api("first", "home")["aceMusic"])
            self.api("pc", "spaces", op="create", name="Separate", version=0)
            self.assertFalse(self.api("pc", "home")["aceMusic"])
            ready.assert_called_once()
