import io
import json
import subprocess
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import live_desktop
from noca_win import tray
from noca_win.tray import Drafts
from relay import LOCAL, Relay, make_app
from starlette.testclient import TestClient


class QuickTrayTest(unittest.TestCase):
    def test_draft_is_single_use_and_bound_to_signed_in_personal(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        core = Relay(folder.name)
        self.addCleanup(core.close)
        core.tray_drafts = Drafts()
        key = core.tray_drafts.add('Review this draft.')
        token = core.login('desktop', core.pin)['token']
        owner = core.auth('desktop', token)
        with self.assertRaisesRegex(ValueError, 'Windows command bar'):
            core.dispatch('tray_draft', {'key':key}, 'other', {'id':'paired-test'})
        self.assertEqual(core.dispatch('tray_draft', {'key':key}, 'desktop', owner), {'draft':'Review this draft.'})
        with self.assertRaisesRegex(ValueError, 'expired'):
            core.dispatch('tray_draft', {'key':key}, 'desktop', owner)

    def test_tray_startup_does_not_import_desktop_or_image_backends(self):
        script = r"""
import builtins
import sys
from unittest.mock import patch

blocked = {'numpy', 'openpyxl', 'PIL', 'desk', 'live_desktop', 'form_control'}
original = builtins.__import__

def guarded(name, *args, **kwargs):
    if name.split('.')[0] in blocked:
        raise AssertionError('Heavy tray dependency: ' + name)
    return original(name, *args, **kwargs)

with patch('builtins.__import__', guarded):
    from noca_win import native, tray
    import window_control

    class AtNativeStartup(Exception):
        pass

    with patch.object(window_control, 'native', side_effect=AtNativeStartup):
        try:
            tray._run('', None, None, None, 'Ctrl+/', lambda: '')
        except AtNativeStartup:
            pass
        else:
            raise AssertionError('Tray did not reach native initialization')

    assert not blocked.intersection(sys.modules)
"""
        result = subprocess.run([sys.executable, '-E', '-s', '-B', '-c', script],
                                capture_output=True, text=True, timeout=12)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_windows_notification_routes_context_menu_and_preserves_activation(self):
        receive = tray._notification_action
        self.assertEqual(receive(0,0x1007b,True),"menu")
        self.assertEqual(receive(0,0x10400,True),"summon")
        self.assertEqual(receive(0,0x10401,True),"summon")
        self.assertIsNone(receive(0,0x10205,True))  # Ignore the redundant mouse event.
        self.assertIsNone(receive(0,0x2007b,True))  # Never respond for another icon ID.
        self.assertEqual(receive(1,0x0205,False),"menu")
        self.assertEqual(receive(1,0x0202,False),"summon")
        self.assertIsNone(receive(2,0x0205,False))

    def test_current_code_only_travels_in_the_reply_pipe(self):
        child = SimpleNamespace(stdout=iter([
            '{"id":1,"operation":"connection_code"}',
            '{"id":2,"operation":"connection_code"}',
        ]), wait=lambda **_:0, poll=lambda:0)

        class ReplyPipe(io.StringIO):
            def close(self):
                if not self.closed:
                    self.contents = self.getvalue()
                    super().close()

        child.stdin = replies = ReplyPipe()
        stopping = Event()
        with (patch.object(tray.subprocess,"Popen") as popen,
              patch.object(tray.subprocess,"CREATE_NO_WINDOW",0,create=True),
              patch.object(tray,"print",create=True) as console):
            popen.return_value.__enter__.return_value = child
            worker = tray.start(LOCAL,None,stopping,None,"Ctrl+/",
                                iter(("0123456789","9987654321")).__next__,mode="connection")
            worker.join(4)
            stopping.set()
            self.assertFalse(worker.is_alive())
            self.assertEqual([json.loads(line) for line in replies.contents.splitlines()],[
                {"id":1,"answer":"0123456789"},{"id":2,"answer":"9987654321"},
            ])
            self.assertNotIn("0123456789",str(popen.call_args))
            console.assert_not_called()

    def test_delayed_code_reply_cannot_become_a_draft_key(self):
        with patch.object(tray.Thread,"start"):
            link = tray._TrayLink(Event())
        link.responses.put({"id":1,"answer":"0123456789"})
        link.responses.put({"id":2,"answer":"fixture-draft"})
        link.request_id = 1
        with patch.object(tray,"print",create=True) as write:
            self.assertEqual(link.add("Review a draft"),"fixture-draft")
            self.assertNotIn("0123456789",str(write.call_args))
        for invalid in (None,1234567890,"１２３４５６７８９０","123456789"):
            with patch.object(link,"request",return_value=invalid):
                self.assertEqual(link.connection_code(),"")

    def test_sign_in_does_not_serve_the_code_and_preserves_its_lifecycle(self):
        with tempfile.TemporaryDirectory() as folder, patch("relay.secrets.randbelow",side_effect=[12345,54321]):
            core = Relay(folder)
            try:
                with TestClient(make_app(core),base_url=LOCAL) as client:
                    headers = {"Origin":LOCAL,"X-Relay":"1"}
                    for path in ("/","/app.js","/api/health","/api/connection_code"):
                        self.assertFalse(core.pin.encode() in client.get(path).content)
                    response = client.post("/api/login",headers=headers,json={"code":core.pin})
                    self.assertEqual(response.status_code,200)
                    token = response.json()["token"]
                    expires = core.auth("desktop",token)["expires"]
                    with patch("relay.time.time",return_value=expires):
                        self.assertFalse(core.auth("desktop",token))
                with self.assertRaises(ValueError):
                    core.login("paired-fixture",core.pin)
                first = core.pin
            finally:
                core.close()

            other = Relay(folder)
            try:
                self.assertNotEqual(first,other.pin)
                with self.assertRaisesRegex(ValueError,"Incorrect or expired code"):
                    other.login("desktop",first)
                self.assertTrue(other.login("desktop",other.pin)["token"])
            finally:
                other.close()

    def test_short_lived_draft_expires(self):
        drafts = Drafts()
        with patch('noca_win.tray.monotonic', return_value=0):
            key = drafts.add('Only until the deadline.')
        with patch('noca_win.tray.monotonic', return_value=120):
            self.assertEqual(drafts.take(key), '')

    def test_window_context_requires_same_foreground_and_rechecks_after_read(self):
        selected = SimpleNamespace(handle=44, pid=15, name='Fixture editor')
        api = SimpleNamespace(window_snapshot=lambda _:selected, active_root_handle=lambda:44)
        with (patch('live_desktop.windows.target', return_value=selected),
              patch('noca_win.uia.selected_text', return_value='selected text') as read):
            self.assertEqual(live_desktop.command_bar_context(api, selected), ('Fixture editor\nselected text', True))
            api.active_root_handle=lambda:99
            with self.assertRaisesRegex(OSError, 'window changed'):
                live_desktop.command_bar_context(api, selected)
            self.assertEqual(read.call_count, 1)
            api.active_root_handle=lambda:44

            def moved(*_):
                api.active_root_handle=lambda:99
                return 'stale text'

            read.side_effect=moved
            with self.assertRaisesRegex(OSError, 'window changed'):
                live_desktop.command_bar_context(api, selected)
