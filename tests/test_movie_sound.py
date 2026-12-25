"""Exercise offline voice selection and transport without any speech packages."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import wave

import movie_edit
import movie_jobs
import movie_sound as sound
import movie_voice as worker


class MixingTests(TestCase):
    def test_narration_levels_match_without_amplifying_pauses_or_clipping_peaks(self):
        import numpy as np
        time = np.arange(worker.RATE)/worker.RATE
        tone = np.sin(2*np.pi*200*time)
        quiet = worker._line(.02*tone, worker.RATE)
        loud = worker._line(.8*tone, worker.RATE)
        np.testing.assert_allclose(quiet, loud, atol=1e-6)
        self.assertAlmostEqual(float(np.sqrt(np.mean(quiet[240:-240]**2))), worker.NARRATION_RMS, places=5)
        transient = .02*tone
        transient[worker.RATE//2] = 1
        self.assertLessEqual(float(np.max(np.abs(worker._line(transient, worker.RATE)))), worker.NARRATION_PEAK)
        track = worker._place([quiet, loud])
        self.assertEqual(len(track), worker.RATE*worker.DURATION)
        self.assertFalse(track[:worker.RATE].any())
        self.assertFalse(track[24*worker.RATE:].any())
        self.assertAlmostEqual(float(np.max(np.abs(track))), float(np.max(np.abs(loud))))

    def test_score_ducks_before_speech_and_recovers_after_the_release(self):
        import numpy as np
        rate = movie_edit._RATE
        music = np.full((2, 30*rate), .2, dtype=np.float32)
        voice = np.zeros_like(music)
        voice[:, 6*rate:9*rate] = .15
        voice[:, 7*rate:7*rate+rate//5] = 0
        with mock.patch.object(movie_edit, "np", np, create=True):
            mix = movie_edit._mixdown(voice, music)
            # Scaling either input leaves the dialogue and score targets consistent.
            np.testing.assert_allclose(mix, movie_edit._mixdown(.25*voice, .5*music), atol=1e-7)
        self.assertAlmostEqual(float(mix[0, 4*rate]), .070, places=3)
        self.assertLess(mix[0, int(5.96*rate)], .070)
        self.assertAlmostEqual(float(mix[0, int(7.1*rate)]), .022, places=3)
        self.assertLess(mix[0, int(9.3*rate)], .070)
        self.assertAlmostEqual(float(mix[0, 10*rate]), .070, places=3)
        self.assertAlmostEqual(float(mix[0, 27*rate]), .105, places=3)


class SpeechTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, RELAY_SPEECH_ROOT=str(self.root)))
        self.python = self.touch("venv/Scripts/python.exe")
        self.target = self.root/"take.wav"
        self.story = ["A boat crosses the harbor.", "One last letter.", "No way back."]

    def touch(self, name):
        dest = self.root/name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.touch()
        return dest

    def test_preflight_requires_both_qwen_models_or_specific_installed_voice(self):
        self.assertFalse(sound.installed())
        self.touch(worker.GEEKY)
        self.touch("venv/Lib/site-packages/en_core_web_sm/__init__.py")
        hub = Path("hf/hub/models--hexgrad--Kokoro-82M")
        ref = self.touch(hub/"refs/main")
        ref.write_text("../outside")
        for name in ("config.json","kokoro-v1_0.pth","voices/af_heart.pt"):
            self.touch(hub/"snapshots"/("a"*40)/name)
        self.assertFalse(sound.installed())
        ref.write_text("a"*40)
        self.assertEqual(sound.installed(),"af_heart")
        with self.assertRaises(ValueError):
            sound.preflight("am_michael")
        self.touch(worker.SUITE/"qwen_tts/inference/qwen3_tts_model.py")
        for name in ("config.json","model.safetensors","speech_tokenizer/config.json","merges.txt","vocab.json",
                     "generation_config.json","preprocessor_config.json","tokenizer_config.json",
                     "speech_tokenizer/preprocessor_config.json"):
            self.touch(worker.QWEN/name)
        self.assertEqual(sound.installed(),"af_heart")
        self.touch(worker.QWEN/"speech_tokenizer/model.safetensors")
        self.assertEqual(sound.installed(),"qwen")
        self.assertEqual(sound.preflight("qwen"),(self.root,self.python))

    def test_auto_respects_silent_and_instrumental_requests(self):
        with mock.patch.object(sound,"installed",return_value="am_michael") as installed:
            for phrase in ("silent","no narration","without a voiceover","music only","instrumental"):
                self.assertFalse(movie_jobs.auto_narrator("Make a trailer, "+phrase))
            installed.assert_not_called()
            self.assertEqual(movie_jobs.auto_narrator("Make a trailer."),"am_michael")
            self.assertEqual(movie_jobs.auto_narrator("Make a trailer about a silent highway."),"am_michael")
            with mock.patch.object(movie_jobs,"score_choices",return_value=["suspense"]):
                for phrase in ("in total silence","without a soundtrack","no audio"):
                    prompt = "Make a thriller trailer "+phrase
                    self.assertFalse(movie_jobs.auto_narrator(prompt))
                    self.assertEqual(movie_jobs.soundtrack_choice(None,prompt,None,None),{})

    def test_fixed_premise_uses_sentence_breaks_without_duplicating_short_titles(self):
        script = lambda p: sound.lines(dict(plan=dict(premise=p)))
        self.assertEqual(script("The last boat leaves."),["The last boat leaves."])
        story = ["After a foggy night,", "a sailor discovers a ship beyond the harbor.",
                 "Its crew disappeared years ago."]
        self.assertEqual(script(" ".join(story)),story)
        for p in ("", "word "*47,"Look [around]","<voice>"):
            with self.assertRaises(ValueError):
                script(p)

    def test_untrusted_values_cannot_choose_code_or_urls(self):
        for lines,voice in (([], "qwen"),(["hello"]*4,"qwen"),(["read\nthis"],"af_heart"),
                            (["x"*261],"am_adam"),(["<audio>"],"qwen"),(self.story,"../other"),
                            (self.story,["qwen"])):
            with self.assertRaises(ValueError):
                worker.validate(lines,voice)
        for event in ("socket.connect","socket.getaddrinfo","socket.sendto","subprocess.Popen","os.system"):
            with self.assertRaises(PermissionError):
                worker._offline(event, ())

    def patch_worker(self):
        self.enterContext(mock.patch.object(sound,"preflight",return_value=(self.root,self.python)))
        self.release = self.enterContext(mock.patch("comfy_runtime.release_idle"))
        self.spawn = self.enterContext(mock.patch("movie_sound.subprocess.Popen"))
        self.proc = self.spawn.return_value.__enter__.return_value
        self.proc.returncode = 0
        self.proc.poll.return_value = 0

    def test_inputs_are_private_and_worker_runs_isolated_offline(self):
        self.patch_worker()
        def record(payload, timeout):
            if payload:
                raise subprocess.TimeoutExpired("worker",timeout)
            with wave.open(str(self.target),"wb") as f:
                f.setparams((1,2,24000,0,"NONE","raw"))
                f.writeframes(bytes(1440000))
        self.proc.communicate.side_effect = record
        sound.record(self.target,self.story,lambda:False,"am_adam")
        self.release.assert_not_called()
        args, opts = self.spawn.call_args
        self.assertEqual(args[0][:3],[str(self.python),"-I","-B"])
        self.assertNotIn(self.story[0],str(args))
        self.assertEqual(opts["cwd"],self.root)
        self.assertEqual(opts["stderr"],subprocess.DEVNULL)
        self.assertEqual(opts["env"]["HF_HUB_OFFLINE"],"1")
        self.assertEqual(opts["env"]["TRANSFORMERS_OFFLINE"],"1")
        self.assertEqual(opts["env"]["CUDA_VISIBLE_DEVICES"],"-1")
        self.assertEqual(json.loads(self.proc.communicate.call_args_list[0].args[0]),
                         dict(voice="am_adam",mood="suspense",lines=self.story,target=str(self.target)))
        self.assertIsNone(self.proc.communicate.call_args.args[0])
        with self.assertRaises(ValueError):
            sound.record(self.target,self.story,lambda:False,"qwen")
        self.spawn.assert_called_once()

    def test_cancelled_worker_and_invalid_audio_do_not_fall_back(self):
        self.patch_worker()
        self.proc.poll.return_value = None
        with self.assertRaisesRegex(ValueError,"stopped"):
            sound.record(self.target,self.story,mock.Mock(side_effect=[False,True]),"qwen")
        self.proc.kill.assert_called_once()
        self.proc.wait.assert_called_once()
        self.release.assert_called_once()
        self.proc.poll.return_value = 0
        self.proc.returncode = 2
        with self.assertRaisesRegex(ValueError,"Shorten"):
            sound.record(self.target,self.story,lambda:False,"qwen")
        self.proc.returncode = 0
        self.proc.communicate.side_effect = lambda *a,**kw:self.target.write_bytes(b"short")
        with self.assertRaisesRegex(ValueError,"RelaySpeech"):
            sound.record(self.target,self.story,lambda:False,"qwen")
        self.assertEqual(self.spawn.call_count,3)

    def test_mix_requires_a_score_and_live_job_guard(self):
        movie = dict(voice="af_heart",plan=dict(premise="A light at sea."),localScore=dict(movieScore="drama"))
        guard, stage = mock.Mock(), mock.Mock()
        with mock.patch.object(sound,"record") as record, mock.patch("movie_edit.mix") as mix:
            def create(track):
                return sound.create(self.python,self.root,movie,track,guard,stage,lambda:False)
            self.assertEqual(create(None),self.root/"narration.wav")
            self.assertEqual(record.call_args.args[-1],"af_heart")
            self.assertEqual(record.call_args.kwargs["mood"],"drama")
            mix.assert_not_called()
            score = self.root/"score.wav"
            self.assertEqual(create(score),self.root/"mix.wav")
            self.assertEqual(mix.call_args.args[1:3],(self.root/"narration.wav",score))
            guard.side_effect = ValueError("stopped")
            with self.assertRaisesRegex(ValueError,"stopped"):
                create(score)
            self.assertEqual(record.call_count,2)
            mix.assert_called_once()
