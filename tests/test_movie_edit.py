"""Temporary files and synthetic frames only. No ComfyUI, models, or PyAV required."""
from fractions import Fraction
import json
from pathlib import Path
import struct
import subprocess
import sys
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

    def test_private_paths_bad_titles_and_too_many_shots_cannot_start(self):
        for shots,title in (([],"x"),([self.shot]*7,"x"),([self.shot],"x\ny"),
                            ([self.shot],"x"*81),([self.root/"missing"],"x")):
            with self.assertRaises(ValueError):
                edit.assemble(sys.executable,shots,title,self.target)
        with self.assertRaises(ValueError):
            self.run_cut(stopped=lambda:True)
        self.process.assert_not_called()
