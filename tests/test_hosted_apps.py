"""Synthetic Windows frame and package identities. No native API calls."""
from dataclasses import replace
from unittest import TestCase, mock

import desktop_apps as apps
from window_control import Target


class HostedCalculatorTests(TestCase):
    def setUp(self):
        self.frame=Target(0x100000042, 103, 7, "ApplicationFrameHost.exe", "Unrelated title")
        path, aliases=apps._SYSTEM["Calculator"]
        self.calculator=apps.App("Calculator",path,aliases=aliases)
        self.packaged=apps.App("Localized",app_id="Microsoft.WindowsCalculator_8wekyb3d8bbwe!App")
        self.owners={self.frame.handle:self.frame.pid, 85:self.frame.pid, 86:202, 87:202}
        self.children=[85,86,87]
        self.user=mock.Mock()
        self.enterContext(mock.patch.object(apps.ctypes,"WinDLL",create=True,return_value=self.user))
        self.enterContext(mock.patch.object(apps.ctypes,"WINFUNCTYPE",create=True,
                                            return_value=lambda callback:callback))
        self.identity=self.enterContext(mock.patch("desktop_apps._process_app_id",return_value=self.packaged.app_id))

        def enumerate_children(parent,callback,unused):
            self.assertEqual(self.frame.handle,parent)
            for child in self.children:
                if not callback(child,unused):
                    break

        def get_process(hwnd,pid):
            pid._obj.value=self.owners.get(hwnd,0)
            return 1 if pid._obj.value else 0

        self.user.EnumChildWindows.side_effect=enumerate_children
        self.user.GetWindowThreadProcessId.side_effect=get_process
        self.user.IsChild.return_value=True

    def test_hosted_alias_and_exact_registered_package(self):
        self.assertTrue(apps.matches(self.calculator,self.frame))
        self.identity.assert_called_once_with(202)
        self.assertTrue(apps.matches(self.packaged,self.frame))
        self.assertTrue(apps.matches(self.calculator,replace(self.frame,app="CalculatorApp.exe")))
        self.assertEqual(self.user.EnumChildWindows.call_count,2)

    def test_host_title_and_related_ids_never_suffice(self):
        titled=replace(self.frame,title="Calculator")
        for app in (apps.App("Calculator","editor.exe"),apps.App("Other",app_id="Other_abcdefghijklm!App")):
            self.assertFalse(apps.matches(app,titled))
        self.user.EnumChildWindows.assert_not_called()
        for wrong in (None,self.packaged.app_id+"2","Microsoft.Other_8wekyb3d8bbwe!App"):
            self.identity.return_value=wrong
            self.assertFalse(apps.matches(self.calculator,titled))
        self.children=[85]
        self.identity.return_value=self.packaged.app_id
        self.assertFalse(apps.matches(self.calculator,titled))

    def test_stale_ambiguous_and_unreadable_children_fail_closed(self):
        self.assertFalse(apps.matches(self.calculator,replace(self.frame,handle=0)))
        self.assertFalse(apps.matches(self.calculator,replace(self.frame,pid=999)))
        self.user.EnumChildWindows.assert_not_called()
        self.owners[87]=203
        self.assertFalse(apps.matches(self.calculator,self.frame))
        self.children=[86,88]
        self.assertFalse(apps.matches(self.calculator,self.frame))
        self.children=[86]*400
        self.assertFalse(apps.matches(self.calculator,self.frame))
        self.children=[86]
        self.user.IsChild.return_value=False
        self.assertFalse(apps.matches(self.calculator,self.frame))
        self.user.IsChild.return_value=True
        self.identity.side_effect=OSError("unavailable")
        self.assertFalse(apps.matches(self.calculator,self.frame))
        def switched(pid):
            self.owners[86]=208
            return self.packaged.app_id
        self.identity.side_effect=switched
        self.assertFalse(apps.matches(self.calculator,self.frame))
