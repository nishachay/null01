"""Unit tests for cross-platform input backends (Linux, macOS Quartz, Windows SendInput)."""
import ctypes
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

from daemon import input_backend as ib


class TestInputBackend(unittest.TestCase):
    def test_detect_platform(self):
        self.assertEqual(ib.detect_platform("linux"), "linux")
        self.assertEqual(ib.detect_platform("darwin"), "macos")
        self.assertEqual(ib.detect_platform("win32"), "windows")
        self.assertEqual(ib.detect_platform("cygwin"), "windows")

    def test_windows_struct_alignment_and_pointer_mapping(self):
        self.assertGreaterEqual(ctypes.sizeof(ib._INPUT), ctypes.sizeof(ib._MOUSEINPUT))
        sent = []

        def fake_send_mouse(dx=0, dy=0, mouse_data=0, flags=0):
            sent.append((dx, dy, mouse_data, flags))

        with patch.object(ib, "_win32_send_mouse", side_effect=fake_send_mouse):
            ptr = ib.WindowsPointer(screen_w=1920, screen_h=1080)
            ptr.move_to(1919, 1079)
            self.assertEqual(sent[-1][0], 65535)
            self.assertEqual(sent[-1][1], 65535)
            self.assertEqual(sent[-1][3], ib.MOUSEEVENTF_MOVE | ib.MOUSEEVENTF_ABSOLUTE)

            ptr.click_left(hold_s=0.0, non_blocking=False)
            self.assertEqual(sent[-2][3], ib.MOUSEEVENTF_LEFTDOWN)
            self.assertEqual(sent[-1][3], ib.MOUSEEVENTF_LEFTUP)

            mouse = ib.WindowsMouse()
            mouse.scroll(2)
            self.assertEqual(sent[-1][2], 240)
            self.assertEqual(sent[-1][3], ib.MOUSEEVENTF_WHEEL)

    def test_macos_quartz_backend_mock(self):
        posted = []
        fake_q = types.SimpleNamespace(
            kCGEventMouseMoved=5,
            kCGEventLeftMouseDown=1,
            kCGEventLeftMouseUp=2,
            kCGEventRightMouseDown=3,
            kCGEventRightMouseUp=4,
            kCGMouseButtonLeft=0,
            kCGMouseButtonRight=1,
            kCGScrollEventUnitLine=1,
            kCGScrollEventUnitPixel=0,
            kCGHIDEventTap=0,
            kCGEventFlagMaskCommand=0x100000,
            CGEventCreate=lambda _: "ev",
            CGEventGetLocation=lambda _: types.SimpleNamespace(x=100.0, y=200.0),
            CGEventCreateMouseEvent=lambda _, t, pos, btn: ("mouse", t, pos, btn),
            CGEventCreateScrollWheelEvent=lambda _, unit, cnt, amt: ("scroll", unit, cnt, amt),
            CGEventCreateKeyboardEvent=lambda _, code, down: ["key", code, down],
            CGEventSetFlags=lambda ev, flags: ev.append(flags),
            CGEventPost=lambda tap, ev: posted.append(ev),
        )
        with patch.dict(sys.modules, {"Quartz": fake_q}):
            ptr = ib.MacOSPointer(screen_w=1280, screen_h=720)
            ptr.move_to(300, 400)
            ptr.click_right(hold_s=0.0, non_blocking=False)
            self.assertEqual(posted[0], ("mouse", 5, (300.0, 400.0), 0))
            self.assertEqual(posted[1], ("mouse", 3, (300.0, 400.0), 1))
            self.assertEqual(posted[2], ("mouse", 4, (300.0, 400.0), 1))

            pk = ib.MacOSPasteKey()
            self.assertTrue(pk.send_paste())
            self.assertTrue(pk.send_enter())

    def test_clipboard_dispatch(self):
        with patch("shutil.which", side_effect=lambda c: "/usr/bin/" + c if c == "pbcopy" else None):
            with patch.object(ib, "_pipe_to_cmd", return_value=True) as pipe:
                self.assertTrue(ib.copy_to_clipboard("hello", plat="macos"))
                pipe.assert_called_once_with(["pbcopy"], b"hello")

        with patch("shutil.which", side_effect=lambda c: "C:\\clip.exe" if c == "clip" else None):
            with patch.object(ib, "_pipe_to_cmd", return_value=True) as pipe:
                self.assertTrue(ib.copy_to_clipboard("hi", plat="windows"))
                pipe.assert_called_once_with(["clip"], "hi".encode("utf-16le"))

    def test_factory_returns_expected_classes(self):
        with patch.object(ib, "_load_quartz", return_value=MagicMock()):
            self.assertIsInstance(ib.create_relative_mouse(plat="macos"), ib.MacOSMouse)
            self.assertIsInstance(ib.create_absolute_pointer(plat="macos"), ib.MacOSPointer)
            self.assertIsInstance(ib.create_paste_key(plat="macos"), ib.MacOSPasteKey)
        self.assertIsInstance(ib.create_relative_mouse(plat="windows"), ib.WindowsMouse)
        self.assertIsInstance(ib.create_absolute_pointer(plat="windows"), ib.WindowsPointer)
        self.assertIsInstance(ib.create_paste_key(plat="windows"), ib.WindowsPasteKey)


if __name__ == "__main__":
    unittest.main()
