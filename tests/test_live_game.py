"""Live game integration using fake windows, key batches and observed boards."""
from io import BytesIO
import struct
from threading import RLock
from types import SimpleNamespace as Obj
from unittest import TestCase, mock

import live_game as game
from live_game_control import GameControl, Paused
from model import Stopped
import tile_capture
import tile_reader
import window_control as windows


START = (2,2,8,16,4,2,4,2,2,4,2,4,4,2,4,2)
FINISH = (2,4,8,16)+START[4:]
WINDOW = Obj(app="firefox.exe",title="2048 • Play the Free Online Game — Mozilla Firefox",handle=7)


class GameTests(TestCase):
    def setUp(self):
        self.task = Obj(live=True,guide=False,automatic=True,choice=Obj(entire=False,target=WINDOW),
                        game_control=GameControl(RLock(),mock.Mock(),mock.Mock()))
        self.stage,self.log,self.guard,self.guidance = (mock.Mock() for _ in range(4))
        self.view = mock.Mock(selected=WINDOW,grid=None)
        self.apply = self.enterContext(mock.patch.object(windows,"apply_step"))
        self.sleep = self.enterContext(mock.patch.object(game.time,"sleep"))
        self.end = self.enterContext(mock.patch.object(game,"_ending",return_value=None))
        self.read = self.enterContext(mock.patch.object(tile_reader,"read"))

    def play(self,*frames):
        self.read.side_effect = [f if isinstance(f,Exception) else (f,"grid") for f in frames]
        return game._play(self.task,self.view,None,None,self.stage,self.log,lambda:False,
                          self.guard,mock.Mock(),self.guidance)

    def run_task(self):
        return game.run(self.task,None,None,self.stage,self.log,lambda:False,
                        self.guard,mock.Mock(),self.guidance)

    def test_only_explicit_standalone_requests(self):
        for prompt in ("Play 2048", "play 2048 in Firefox until game over",
                       "Please play 2048 until the game is over.", "PLAY 2048 on your own!"):
            self.assertTrue(game.requested(prompt))
        for prompt in (None,"2048","Find a game","Do not play 2048","Play 2048 and open a file",
                       "How do I play 2048?", "Play 20480","Play 2048 in a different app"):
            self.assertFalse(game.requested(prompt))

    def test_no_activation_without_live_act_and_exact_title(self):
        with mock.patch.object(windows,"activate") as activate:
            for attr,value in (("guide",True),("automatic",False),("live",False),("game_control",None)):
                with mock.patch.object(self.task,attr,value),self.assertRaises(ValueError):
                    self.run_task()
            for app,title in (("other.exe",WINDOW.title),("firefox.exe","Other 2048 - Mozilla Firefox")):
                self.task.choice.target=Obj(app=app,title=title)
                with self.assertRaises(ValueError):
                    self.run_task()
            activate.assert_not_called()

    def test_ambiguous_or_absent_game_never_picks_a_window(self):
        self.task.choice=Obj(entire=True,target=None)
        with mock.patch.object(windows,"desktop_windows",side_effect=[[],[WINDOW,WINDOW]]), \
             mock.patch.object(windows,"activate") as activate:
            for _ in range(2):
                with self.assertRaises(ValueError):
                    self.run_task()
            activate.assert_not_called()

    def test_whole_desktop_narrows_to_one_window_for_the_entire_game(self):
        self.task.choice=Obj(entire=True,target=None)
        with mock.patch.object(windows,"desktop_windows",return_value=[WINDOW]), \
             mock.patch.object(windows,"activate",return_value=WINDOW), \
             mock.patch.object(tile_capture,"stream") as stream:
            self.read.return_value=(FINISH,"grid")
            with mock.patch.object(game._View,"capture"):
                self.assertIn("Game over",self.run_task())
            self.guidance.retarget.assert_called_once_with(WINDOW)
            stream.assert_called_once_with(WINDOW)
            stream.return_value.__exit__.assert_called_once()
            self.apply.assert_not_called()

    def test_rechecks_a_transient_frame_without_replaying_the_key(self):
        self.task.game_control.update("ready","")
        self.task.game_control.command("right")
        result=self.play(START,tile_reader.Unclear(),START,FINISH,FINISH)
        self.assertIn("No legal moves remain",result)
        self.assertIn("4 points",result)
        self.apply.assert_called_once()
        self.assertEqual(self.apply.call_args.args[2],dict(action="key",key="right"))
        self.assertEqual(self.apply.call_args.kwargs,dict(activate=False,game=self.view))
        self.end.assert_not_called()

    def test_changed_after_preview_does_not_overwrite_external_move(self):
        self.apply.side_effect=windows.PreviewChanged("wait")
        with self.assertRaisesRegex(ValueError,"without a Relay move"):
            self.play(START,FINISH)
        self.apply.assert_called_once()

    def test_uncertain_move_is_not_sent_twice(self):
        with self.assertRaisesRegex(ValueError,"No move was replayed"):
            self.play(*([START]*7))
        self.apply.assert_called_once()
        self.end.assert_called_once()

    def test_pause_at_dispatch_requires_new_read_before_resume(self):
        self.task.game_control.update("ready","")
        def pause(*args,**kw):
            self.task.game_control.command("pause")
            self.apply.side_effect=None
            raise Paused()
        def resume(delay):
            if self.task.game_control.paused:
                self.task.game_control.command("right")
                self.task.game_control.command("resume")
        self.apply.side_effect=pause
        self.sleep.side_effect=resume
        self.assertIn("Game over",self.play(START,START,FINISH,FINISH))
        self.assertEqual(self.apply.call_count,2)
        self.assertEqual(self.read.call_count,4)

    def test_takeover_during_planning_never_dispatches(self):
        self.guard.side_effect=[None,Stopped()]
        with self.assertRaises(Stopped):
            self.play(START)
        self.apply.assert_not_called()

    def test_overlay_requires_supporting_move_and_never_clicks_retry(self):
        self.task.game_control.update("ready","")
        self.task.game_control.command("right")
        self.end.return_value="lost"
        self.assertIn("Game over",self.play(START,*([tile_reader.Unclear()]*6)))
        self.apply.assert_called_once()
        self.end.return_value="won"
        with self.assertRaisesRegex(ValueError,"No move was replayed"):
            self.play(START,*([tile_reader.Unclear()]*6))
        self.assertEqual(self.apply.call_count,2)

    def test_blocking_error_overlay_stops_without_replaying_a_move(self):
        self.end.return_value = "error"
        with self.assertRaisesRegex(ValueError, "visible error is blocking"):
            self.play(*([tile_reader.Unclear()] * 6))
        self.apply.assert_not_called()

    def test_delayed_win_overlay_does_not_allow_an_extra_arrow(self):
        before = (1024,1024)+(0,)*14
        after = (2048,0,2)+(0,)*13
        self.task.game_control.update("ready","")
        self.task.game_control.command("left")
        self.assertIn("You win",self.play(before,after))
        self.assertIn("No keys sent",self.play(after))
        self.apply.assert_called_once()
        self.end.assert_not_called()

    def test_view_requires_same_window_focus_size_and_grid(self):
        view=game._View(WINDOW,None,self.guard,self.stage)
        a=Obj(focus=3,size=(200,200),method="print")
        view.board=START
        self.read.return_value=(FINISH,"grid")
        with mock.patch.object(windows,"current_target",return_value=WINDOW) as target, \
             mock.patch.object(windows,"capture",return_value=a) as capture:
            with self.assertRaises(windows.PreviewChanged):
                view.confirm(view.capture())
            for focus,size in ((4,a.size),(3,(400,400))):
                capture.return_value=Obj(focus=focus,size=size,method="print")
                with self.assertRaisesRegex(ValueError,"focus or window size"):
                    view.capture()
            target.return_value=None
            with self.assertRaisesRegex(ValueError,"window changed"):
                view.capture()


class CaptureTests(TestCase):
    def test_bounded_frame_protocol(self):
        data=b"\xff\xd8test\xff\xd9"
        header=struct.pack("<III",200,300,len(data))
        child=Obj(stdin=BytesIO(),stdout=BytesIO(header+data))
        self.assertEqual(tile_capture._next(child),((200,300),data))
        self.assertEqual(child.stdin.getvalue(),b"F")
        for raw in (header[:-1],header+data[:-1],struct.pack("<III",1,1,20_000_000)):
            child.stdout=BytesIO(raw)
            with self.assertRaises(OSError):
                tile_capture._next(child)

    def test_single_window_worker_is_killed_when_reader_times_out(self):
        with mock.patch.object(tile_capture.subprocess,"Popen") as launch, \
             mock.patch.object(tile_capture,"ThreadPoolExecutor") as pool:
            child=launch.return_value.__enter__.return_value
            child.poll.return_value=None
            child.kill.side_effect=lambda:setattr(child.poll,"return_value",1)
            work=pool.return_value.__enter__.return_value.submit.return_value
            work.result.side_effect=tile_capture.TimeoutError()
            with tile_capture.stream(WINDOW) as read:
                with self.assertRaises(ValueError):
                    read(None,"print")
                with self.assertRaises(windows.CaptureError):
                    read(WINDOW,"print")
            work.result.assert_called_once_with(timeout=4)
            child.kill.assert_called_once()
