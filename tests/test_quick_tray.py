import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import live_desktop
from noca_win.tray import Drafts
from relay import Relay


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
            tray._run('', None, None, None, 'Ctrl+/')
        except AtNativeStartup:
            pass
        else:
            raise AssertionError('Tray did not reach native initialization')

    assert not blocked.intersection(sys.modules)
"""
        result = subprocess.run([sys.executable, '-E', '-s', '-B', '-c', script],
                                capture_output=True, text=True, timeout=12)
        self.assertEqual(result.returncode, 0, result.stderr)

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
