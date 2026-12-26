"""Offline synthetic buffer/geometry checks. Never capture a window or monitor."""
import ctypes as c
from types import SimpleNamespace
from unittest import TestCase, mock

from PIL import Image

import window_capture_fallback as w


class FallbackTests(TestCase):
    def setUp(self):
        self.api = mock.Mock()
        self.user = self.api._user32
        self.user.GetClientRect.side_effect = self.client
        self.user.ClientToScreen.side_effect = self.origin
        self.api._window_bounds.return_value = SimpleNamespace(x=-120, y=10, width=120, height=110)
        self.selected = SimpleNamespace(handle=83)

    @staticmethod
    def client(hwnd, rect):
        rect._obj.right, rect._obj.bottom = 100, 70
        return True

    @staticmethod
    def origin(hwnd, pt):
        pt._obj.x, pt._obj.y = -110, 40
        return True

    def test_client_only_crop_includes_dpi_aware_negative_origin(self):
        self.assertEqual(w._client_origin(self.api, 83, 100, 70, w._Size(120,110)), (10,30))
        self.assertEqual(w._client_origin(self.api, 83, 100, 70, w._Size(100,70)), (0,0))
        self.user.GetWindowRect.assert_not_called()
        self.user.ClientToScreen.assert_called_with(83, mock.ANY)

    def test_stale_or_out_of_bounds_client_cannot_be_cropped(self):
        self.user.GetWindowRect.return_value = False
        for width, size in [(101,w._Size(100,70)),(100,w._Size(130,120))]:
            with self.assertRaises(ValueError):
                w._client_origin(self.api, 83, width, 70, size)
        self.api._window_bounds.return_value.x = -2
        with self.assertRaises(ValueError):
            w._client_origin(self.api, 83, 100, 70, w._Size(120,110))

    def test_texture_pitch_and_bgra(self):
        raw = c.create_string_buffer(bytes([1,2,3,4,50,60,70,80,7,6,5,9]))
        mapped = w._Mapped(c.addressof(raw), 8, 0)
        image = w._pixels(mapped, 1, 2)
        self.assertEqual(image.mode, "RGB")
        self.assertEqual(image.tobytes(), bytes([3,2,1,5,6,7]))
        for invalid in (w._Mapped(), w._Mapped(c.addressof(raw),3,0)):
            with self.assertRaises(ValueError):
                w._pixels(invalid, 1, 2)

    def test_bad_target_never_opens_capture_and_failures_stay_window_only(self):
        with mock.patch.object(w, "_capture") as capture:
            for width,height in ((0,70),(100,10),(40000,100),(10000,10000)):
                with self.assertRaises(ValueError):
                    w.capture_client(self.api,self.selected,width,height)
            with self.assertRaises(ValueError):
                w.capture_client(self.api,SimpleNamespace(handle=0),100,70)
            capture.assert_not_called()
            capture.return_value = Image.new("RGB",(100,70),"black")
            with self.assertRaisesRegex(ValueError,"blank"):
                w.capture_client(self.api,self.selected,100,70)
            self.assertEqual(capture.call_args.args[1].value, 83)
            capture.side_effect = OSError()
            with self.assertRaisesRegex(ValueError,"unavailable"):
                w.capture_client(self.api,self.selected,100,70)
        self.api.capture_screen.assert_not_called()

    def test_hresult_failure_prevents_use_of_bad_pointer(self):
        w._checked(1)
        with self.assertRaisesRegex(ValueError,"80004005"):
            w._checked(-2147467259)
        with self.assertRaises(ValueError):
            w._own(mock.Mock(),w._PTR())
