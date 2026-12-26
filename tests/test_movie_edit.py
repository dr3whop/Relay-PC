"""Temporary files and synthetic frames only. No ComfyUI, models, or PyAV required."""
from fractions import Fraction
import json
from pathlib import Path
import struct
import subprocess
import sys
import wave
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import movie_edit as edit


def chunk(tag, data):
    return tag + struct.pack("<I", len(data)) + data + bytes(len(data)%2)


def wav(fmt=1, bits=16, rate=48000, channels=2, *, extra=b"", data=bytes(48)):
    stride = channels * bits // 8
    info = struct.pack("<HHIIHH", fmt, channels, rate, rate*stride, stride, bits)
    return chunk(b"RIFF", b"WAVE" + chunk(b"fmt ",info+extra) + chunk(b"data",data))


class SoundtrackUploadTests(TestCase):
    def test_pcm_float_extensible_and_odd_chunk_padding(self):
        guid = bytes.fromhex("0100000000001000800000aa00389b71")
        for raw in (wav(), wav(3,32), wav(1,24,44100,1), wav(1,8,8000,1,data=bytes(3)),
                    wav(65534,24,extra=struct.pack("<HHI",22,24,3)+guid)):
            edit.validate_wav(raw)

    def test_reject_bad_riff_wrong_codec_extra_data_or_invalid_timing(self):
        good = wav()
        for bad in (b"", good[1:], good[:-1], good+b"x", good.replace(b"WAVE",b"AVI "),
                    wav(3), wav(6), wav(rate=1), wav(channels=4), wav(data=b""),
                    wav(65534,extra=bytes(24)), wav(data=bytes(3)), wav(bits=40),
                    good.replace(b"data",b"LIST"), chunk(b"RIFF",good[8:]+good[36:]),
                    good[:28]+bytes(4)+good[32:]):
            with self.subTest(header=bad[:44]), self.assertRaisesRegex(ValueError,"WAV"):
                edit.validate_wav(bad)


class MovieFrameTests(TestCase):
    def test_private_shot_limit_does_not_raise_the_final_movie_limit(self):
        with TemporaryDirectory() as folder:
            shot = Path(folder)/"shot.mp4"
            with shot.open("wb") as stream:
                stream.truncate(edit._LIMIT+1)
            self.assertEqual(edit._source(shot,shot=True),str(shot))
            with self.assertRaisesRegex(ValueError,"8 MB"):
                edit._source(shot)
            with shot.open("wb") as stream:
                stream.truncate(edit.SHOT_LIMIT+1)
            with self.assertRaisesRegex(ValueError,"24 MB"):
                edit._source(shot,shot=True)

    def setUp(self):
        self.enterContext(mock.patch.multiple(edit, create=True, np=np, Image=Image,
                                               ImageDraw=ImageDraw, ImageFont=ImageFont))

    def test_motion_requires_structured_images_and_sustained_change_away_from_fades(self):
        for kind in ("black","held","one flash","pan"):
            samples = []
            for i in range(80):
                image = Image.new("RGB",(320,180))
                if kind != "black" or i < 10 or i > 70:
                    x = i if kind == "pan" or kind == "one flash" and i == 12 else 32
                    image.paste("white",(x,40,x+48,88))
                edit._inspect(image,samples,i)
            if kind == "pan":
                self.assertGreater(edit._motion(samples,2),0)
            else:
                with self.subTest(kind=kind), self.assertRaisesRegex(ValueError,"Shot 2"):
                    edit._motion(samples,2)

    @staticmethod
    def moving_box(x):
        image = Image.new("RGB",(160,90))
        image.paste("white",(x,20,x+32,50))
        return image

    def test_closing_montage_chooses_sustained_motion_and_centers_ties(self):
        self.assertEqual(edit._lengths(5), (80,)*5)
        self.assertEqual(edit._lengths(6), (80,80,80,80,40,40))
        with mock.patch.object(edit, "_read") as read:
            read.return_value = [self.moving_box(i) for i in range(80)]
            self.assertEqual(edit._montage_start("shot",5),20)
            read.return_value = [self.moving_box(max(i-40,0)) for i in range(80)]
            self.assertGreater(edit._montage_start("shot",6),20)
            read.return_value = [self.moving_box(20)]*80
            with self.assertRaisesRegex(ValueError,"Shot 6"):
                edit._montage_start("shot",6)

    def test_24_fps_keeps_motion_samples_montage_fades_and_title_on_the_same_clock(self):
        self.assertEqual(edit._lengths(5,24), (120,)*5)
        self.assertEqual(edit._lengths(6,24), (120,120,120,120,60,60))
        with mock.patch.object(edit, "_read") as read:
            read.return_value = [self.moving_box(i) for i in range(120)]
            self.assertEqual(edit._montage_start("shot",5,24),30)
            read.assert_called_once_with("shot",number=5,fps=24)
        for fps in (16,24):
            cut = 25*fps
            self.assertEqual(edit._fade(fps//4, cut, fps), .5)
            self.assertEqual(edit._fade(cut-1-fps//4, cut, fps), 4/11)
            self.assertEqual(edit._fade(cut+fps//4, cut, fps), 4/14)
            self.assertEqual(edit._fade(cut+5*fps-1-fps//4, cut, fps), 4/15)
            with mock.patch.object(Image.Image, "transform",return_value=None):
                self.assertEqual(len(list(edit._title("A Test",fps))),5*fps)
            for length,expected in ((5*fps,list(range(3,17))), (5*fps//2,list(range(1,7)))):
                samples = []
                with mock.patch.object(edit, "_sample",side_effect=lambda index:index):
                    for i in range(length):
                        edit._inspect(4*i/fps,samples,i,length,fps)
                self.assertEqual(samples,expected)

    def test_continuity_uses_clear_late_frame_and_rejects_blank_tail(self):
        output = Path(self.enterContext(TemporaryDirectory()))/"still.png"
        blank = Image.new("RGB",(832,480),"black")
        clear = blank.copy()
        clear.paste((90,120,150),(203,83,501,399))
        earlier = clear.copy()
        earlier.paste((180,180,180),(300,99,409,305))
        with mock.patch.object(edit, "_read") as read:
            read.return_value = [earlier]*60+[blank]*8+[clear]+[blank]*8+[earlier]*3
            self.assertEqual(edit._continuity("shot",output), {"frame":68})
            with Image.open(output) as reference:
                self.assertEqual(reference.format,"PNG")
                self.assertEqual(reference.tobytes(),clear.tobytes())
            read.return_value = [earlier]*60+[blank]*20
            with self.assertRaisesRegex(ValueError,"clear late frame"):
                edit._continuity("shot",output)
            read.return_value = [earlier]*90+[blank]*10+[clear]+[blank]*14+[earlier]*5
            self.assertEqual(edit._continuity("shot",output,fps=24), {"frame":100})
            read.assert_called_with("shot",fps=24)

    def test_ducking_anticipates_speech_holds_short_pauses_and_lifts_the_title(self):
        rate = edit._RATE
        voice = np.zeros((2,rate*30),dtype=np.float32)
        bed = np.full_like(voice,.2)
        voice[0,rate*3:rate*6] = .35
        voice[0,rate*4:rate*4+rate//5] = 0
        voice[0,rate*5] = 1
        mixed = edit._mixdown(voice,bed)
        self.assertLessEqual(np.max(np.abs(mixed)),.901)
        self.assertGreater(mixed[0,rate*3],4*mixed[1,rate*3])
        for time in (2.98,3.5,4.18,6.2):
            self.assertLess(mixed[1,int(time*rate)],.5*mixed[1,rate*7])
        self.assertGreater(mixed[1,rate//2],mixed[1,rate*7])
        self.assertGreater(mixed[1,rate*26],mixed[1,rate*7])
        silent = np.zeros_like(voice)
        for a,b in ((silent,bed),(voice,silent)):
            with self.assertRaisesRegex(ValueError,"audible"):
                edit._mixdown(a,b)

    def test_mixed_wav_matches_the_movie_clock_and_has_headroom(self):
        output = Path(self.enterContext(TemporaryDirectory()))/"sound.wav"
        levels = np.full((2,30*edit._RATE),.12,dtype=np.float32)
        levels[:,edit._RATE] = .94
        with mock.patch.object(edit, "_sound",return_value=levels) as source:
            self.assertEqual(edit._mix("voice","score",str(output)), {"samples":1440000})
            source.assert_has_calls([mock.call("voice",1440000),mock.call("score",1440000,full=True)])
        edit.validate_wav(output.read_bytes())
        with wave.open(str(output),"rb") as track:
            self.assertEqual(track.getparams()[:4], (2,2,48000,1440000))
            peak = np.abs(np.frombuffer(track.readframes(1440000),dtype="<i2")).max()
            self.assertGreater(peak,29000)
            self.assertLess(peak,30000)

    def test_decoded_closing_shots_are_checked_independently_without_fades_or_title(self):
        path = Path(self.enterContext(TemporaryDirectory()))/"fixture.mp4"
        path.write_bytes(b"fixture")
        track = SimpleNamespace(codec_context=SimpleNamespace(name="h264"), average_rate=16, frames=480,
                                width=1280, height=720, duration=480, time_base=Fraction(1,16))
        streams = type("Tracks",(list,),{"video":[track],"audio":[]})([track])
        fake = mock.MagicMock(AudioFrame=type("Sound",(),{}))
        self.enterContext(mock.patch.object(edit,"av",fake,create=True))
        movie = fake.open.return_value.__enter__.return_value
        movie.streams = streams
        def frames(frozen):
            for i in range(480):
                shot = i//80+1 if i < 320 else (5 if i < 360 else 6 if i < 400 else 7)
                x = 10 if shot == frozen or shot == 7 else i % 80
                yield SimpleNamespace(is_corrupt=False,width=1280,height=720,pts=i,
                                      time_base=Fraction(1,16),to_image=lambda:self.moving_box(x))
        for frozen in (5,6):
            movie.decode.return_value = frames(frozen)
            with self.assertRaisesRegex(ValueError,f"Shot {frozen} looks frozen"):
                list(edit._read(path,count=6))
        movie.decode.return_value = frames(None)
        motion = []
        self.assertEqual(sum(1 for _ in edit._read(path,count=6,motion=motion)),480)
        self.assertEqual(len(motion),6)

    def test_native_wan_requires_720p_before_upscaling_and_checks_each_frame(self):
        path = Path(self.enterContext(TemporaryDirectory()))/"fixture.mp4"
        path.write_bytes(b"fixture")
        track = SimpleNamespace(codec_context=SimpleNamespace(name="h264"), average_rate=16, frames=80,
                                width=832, height=480, duration=80, time_base=Fraction(1,16))
        fake = mock.MagicMock(AudioFrame=type("Sound",(),{}))
        self.enterContext(mock.patch.object(edit,"av",fake,create=True))
        movie = fake.open.return_value.__enter__.return_value
        movie.streams = type("Tracks",(list,),{"video":[track],"audio":[]})([track])
        frames = [SimpleNamespace(is_corrupt=False,width=832,height=480,pts=i,
                                  time_base=track.time_base,to_image=lambda i=i:self.moving_box(i))
                  for i in range(80)]
        movie.decode.return_value = frames
        request = dict(shot=str(path), fps=16)
        self.assertGreater(edit._worker(request)["motion"],0)
        for size in ((832,480),(1280,704),(1264,720)):
            track.width, track.height = size
            with self.subTest(size=size), self.assertRaisesRegex(ValueError,"1280 × 720"):
                edit._worker(dict(request,native=True))
        track.width, track.height = 1280,720
        for frame in frames[:-1]:
            frame.width, frame.height = 1280,720
        with self.assertRaises(ValueError):
            edit._worker(dict(request,native=True))
        frames[-1].width, frames[-1].height = 1280,720
        self.assertGreater(edit._worker(dict(request,native=True))["motion"],0)

    def test_ltx_source_checks_every_frame_timestamp_and_rejects_other_clocks(self):
        path = Path(self.enterContext(TemporaryDirectory()))/"fixture.mp4"
        path.write_bytes(b"fixture")
        track = SimpleNamespace(codec_context=SimpleNamespace(name="h264"), average_rate=24, frames=120,
                                width=1280, height=704, duration=120, time_base=Fraction(1,24))
        streams = type("Tracks",(list,),{"video":[track],"audio":[]})([track])
        fake = mock.MagicMock(AudioFrame=type("Sound",(),{}))
        self.enterContext(mock.patch.object(edit,"av",fake,create=True))
        movie = fake.open.return_value.__enter__.return_value
        movie.streams = streams
        frames = [SimpleNamespace(is_corrupt=False,width=1280,height=704,pts=i,
                                  time_base=track.time_base,to_image=lambda i=i:self.moving_box(i))
                  for i in range(120)]
        movie.decode.return_value = frames
        self.assertGreater(edit._worker(dict(shot=str(path),fps=24))["motion"],0)
        track.height = 720
        with self.assertRaisesRegex(ValueError,"1280 × 704"):
            edit._worker(dict(shot=str(path),fps=24))
        track.height = 704
        with self.assertRaisesRegex(ValueError,"fps"):
            list(edit._read(path))
        frames[-1].pts = 120
        with self.assertRaisesRegex(ValueError,"fps"):
            list(edit._read(path,fps=24))

    def test_ltx_audio_uses_2000_samples_per_frame_through_the_title(self):
        clock = []
        video = SimpleNamespace(encode=lambda frame=None:None)
        audio = SimpleNamespace(encode=lambda block=None:clock.append((block.pts,block.samples)) if block else None)
        fake = mock.MagicMock()
        fake.VideoFrame.from_image.side_effect = lambda picture:SimpleNamespace()
        fake.AudioFrame.from_ndarray.side_effect = lambda data,**kw:SimpleNamespace(samples=data.shape[1])
        movie = fake.open.return_value.__enter__.return_value
        movie.add_stream.side_effect = [video,audio]
        self.enterContext(mock.patch.object(edit,"av",fake,create=True))
        self.enterContext(mock.patch.object(edit,"_pictures",return_value=[None]*720))
        self.enterContext(mock.patch.object(Image,"blend",return_value=None))
        source = self.enterContext(mock.patch.object(edit,"_sound",return_value=np.zeros((2,1440000),"f")))
        edit._edit("cut",["shot"]*5,"Test","mix",24)
        source.assert_called_once_with("mix",1440000)
        movie.add_stream.assert_any_call("libx264",rate=24)
        self.assertEqual(clock,[(i*2000,2000) for i in range(720)])

    def test_title_art_is_in_the_safe_area_and_readable(self):
        for title in ("A Long Crossing", "Open Water"):
            frame = next(edit._title(title))
            self.assertEqual(frame.size,(1280,720))
            light = np.asarray(frame.convert("L")) > 100
            self.assertGreater(light.sum(), 500)
            self.assertFalse(light[:,:60].any() or light[:,1220:].any())


class MovieEditorTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.shot = self.root/"shot.mp4"
        self.shot.write_bytes(b"staged fixture")
        self.target = self.root/"out.mp4"
        self.process = self.enterContext(mock.patch.object(edit.subprocess,"Popen"))
        self.proc = self.process.return_value.__enter__.return_value
        self.proc.poll.return_value = self.proc.returncode = 0
        self.report = dict(shots=1, frames=160, seconds=10, width=1280, height=720, audio=False, motion=[3.2])

    def run_cut(self, **options):
        return edit.assemble(sys.executable,[self.shot],"Test Title",self.target,**options)

    def test_preflight_and_independent_source_review(self):
        self.proc.communicate.side_effect = [(b'{"ready":true}',None), (b'{"motion":3.2}',None),
                                              (b'{"error":"Shot 1 looks frozen."}',None)]
        edit.preflight(sys.executable)
        self.assertEqual(edit.check_shot(sys.executable,self.shot),3.2)
        with self.assertRaisesRegex(ValueError,"frozen"):
            edit.check_shot(sys.executable,self.shot)

    def test_export_uses_isolated_worker_private_staging_and_no_overwrite(self):
        def encode(*,input,timeout):
            request = json.loads(input)
            self.assertEqual(request["title"],"Test Title")
            self.assertEqual(request["shots"],[str(self.shot)])
            self.assertNotEqual(request["path"],str(self.target))
            Path(request["path"]).write_bytes(b"finished")
            return json.dumps(self.report).encode(),None
        self.proc.communicate.side_effect = encode
        self.assertEqual(self.run_cut(),self.report)
        self.assertEqual(self.target.read_bytes(),b"finished")
        args = self.process.call_args.args[0]
        self.assertEqual(args,[sys.executable,"-I","-B",str(Path(edit.__file__).resolve())])
        self.assertEqual(set(self.root.iterdir()),{self.shot,self.target})
        with self.assertRaises(ValueError):
            self.run_cut()
        self.process.assert_called_once()

    def test_reference_and_mix_are_create_only_and_validate_worker_results(self):
        for helper,args,kind,valid,bad in (
            (edit.continuity_frame,[self.shot],"continuity",{"frame":73},{"frame":2}),
            (edit.mix,[self.shot,self.shot],"voice",{"samples":1440000},{"samples":1440})):
            target = self.root/kind
            def worker(*,input,timeout):
                request = json.loads(input)
                self.assertEqual(request[kind],str(self.shot))
                self.assertNotEqual(request["path"],str(target))
                Path(request["path"]).write_bytes(b"verified")
                return json.dumps(report).encode(),None
            self.proc.communicate.side_effect = worker
            report = bad
            with self.assertRaisesRegex(ValueError,"decode"):
                helper(sys.executable,*args,target)
            self.assertFalse(target.exists())
            report = valid
            self.assertEqual(helper(sys.executable,*args,target),valid)
            self.assertEqual(target.read_bytes(),b"verified")
            with self.assertRaisesRegex(ValueError,"new local"):
                helper(sys.executable,*args,target)

    def test_stop_and_timeout_terminate_only_the_editor(self):
        self.proc.poll.return_value = None
        self.proc.communicate.side_effect = [subprocess.TimeoutExpired("editor",1), (b"",None)]
        with self.assertRaisesRegex(ValueError,"Stopped"):
            self.run_cut(stopped=mock.Mock(side_effect=[False,False,True]))
        self.proc.kill.assert_called_once()
        self.assertFalse(self.target.exists())
        with mock.patch.object(edit.time,"monotonic",side_effect=[0,241]):
            with self.assertRaisesRegex(ValueError,"timed out"):
                self.proc.communicate.side_effect = [(b"",None)]
                self.run_cut()
        self.assertFalse(self.target.exists())

    def test_wrong_duration_or_soundtrack_and_malformed_response_fail_closed(self):
        self.proc.communicate.return_value = json.dumps(self.report).encode(),None
        for count,audio in ((1,True),(2,False),(True,False)):
            with self.assertRaises(ValueError):
                edit.verify(sys.executable,self.shot,count,audio=audio)
        self.proc.communicate.return_value = b"broken",None
        with self.assertRaises(ValueError):
            self.run_cut()
        self.assertFalse(self.target.exists())

    def test_six_shot_reports_require_thirty_seconds_and_six_motion_measurements(self):
        valid = dict(self.report,shots=6,frames=480,seconds=30,motion=[3.2]*6)
        self.proc.communicate.return_value = json.dumps(valid).encode(),None
        self.assertEqual(edit.verify(sys.executable,self.shot,6),valid)
        for bad in (dict(valid,motion=[3.2]*5),dict(valid,frames=560,seconds=35)):
            self.proc.communicate.return_value = json.dumps(bad).encode(),None
            with self.assertRaises(ValueError):
                edit.verify(sys.executable,self.shot,6)

    def test_selected_fps_passes_to_each_isolated_worker_and_binds_returned_frame_counts(self):
        report = dict(self.report,shots=5,frames=720,seconds=30,motion=[3.2]*5)
        def worker(*,input,timeout):
            request = json.loads(input)
            self.assertEqual(request["fps"],24)
            if "continuity" in request or "shots" in request:
                Path(request["path"]).write_bytes(b"verified")
            if "shot" in request:
                return b'{"motion":3.2}',None
            if "continuity" in request:
                return b'{"frame":103}',None
            return json.dumps(report).encode(),None
        self.proc.communicate.side_effect = worker
        self.assertEqual(edit.check_shot(sys.executable,self.shot,fps=24),3.2)
        still = self.root/"still.png"
        self.assertEqual(edit.continuity_frame(sys.executable,self.shot,still,fps=24), {"frame":103})
        self.assertEqual(edit.assemble(sys.executable,[self.shot]*5,"Test",self.target,fps=24),report)
        self.assertEqual(edit.verify(sys.executable,self.target,5,fps=24),report)
        report["frames"] = 480
        with self.assertRaisesRegex(ValueError,"decode"):
            edit.verify(sys.executable,self.target,5,fps=24)

    def test_native_flag_is_typed_and_only_applies_to_wan_shots(self):
        for options in (dict(native=1),dict(native="false"),dict(native=True,fps=24)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                edit.check_shot(sys.executable,self.shot,**options)
        self.process.assert_not_called()
        self.proc.communicate.return_value = b'{"motion":3.2}',None
        for native in (False, True):
            edit.check_shot(sys.executable, self.shot, **({"native":True} if native else {}))
            request = json.loads(self.proc.communicate.call_args.kwargs["input"])
            self.assertIs(request["native"], native)

    def test_other_rates_cannot_launch_a_worker(self):
        for rate in (None,0,True,24.0,"16",30):
            for helper,args in ((edit.verify,[self.shot,1]), (edit.check_shot,[self.shot]),
                                (edit.assemble,[[self.shot],"Test",self.target]),
                                (edit.continuity_frame,[self.shot,self.target])):
                with self.subTest(rate=rate,helper=helper), self.assertRaisesRegex(ValueError,"fps"):
                    helper(sys.executable,*args,fps=rate)
        self.process.assert_not_called()

    def test_private_paths_bad_titles_and_too_many_shots_cannot_start(self):
        for shots,title in (([],"x"),([self.shot]*7,"x"),([self.shot],"x\ny"),
                            ([self.shot],"x"*81),([self.root/"missing"],"x")):
            with self.assertRaises(ValueError):
                edit.assemble(sys.executable,shots,title,self.target)
        with self.assertRaises(ValueError):
            self.run_cut(stopped=lambda:True)
        self.process.assert_not_called()
