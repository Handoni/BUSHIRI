import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agents"))
if sys.platform == "win32":
    import raw_input


@unittest.skipUnless(sys.platform == "win32", "Windows Raw Input")
class RawDeviceTests(unittest.TestCase):
    def setUp(self):
        self.reader = raw_input.RawInput.__new__(raw_input.RawInput)
        self.reader.absolute_positions = {}

    def classify(self, kind, device=42, x=0, y=0, buttons=0, absolute=False):
        def fill(handle, command, target):
            if isinstance(target, raw_input.Header):
                target.kind, target.device = kind, device
            else:
                self.assertEqual(kind, 0, "Only mouse packets need a payload")
                target.mouse.x, target.mouse.y = x, y
                target.mouse.buttons, target.mouse.flags = buttons, int(absolute)

        with patch.object(raw_input, "read_packet", side_effect=fill):
            return self.reader.device_activity(1)

    def test_only_device_backed_keyboard_or_mouse_counts(self):
        self.assertEqual(self.classify(1), "keyboard")
        self.assertIsNone(self.classify(1, device=0))
        self.assertIsNone(self.classify(0, device=0, x=2))
        self.assertIsNone(self.classify(2))

    def test_motion_buttons_and_wheel_count_but_empty_mouse_reports_do_not(self):
        self.assertIsNone(self.classify(0))
        for action in (dict(x=-1), dict(y=2), dict(buttons=1), dict(buttons=0x400)):
            self.assertEqual(self.classify(0, **action), "mouse")
        self.assertEqual(self.classify(0, x=40, absolute=True), "mouse")
        self.assertIsNone(self.classify(0, x=40, absolute=True))
        self.assertEqual(self.classify(0, x=41, absolute=True), "mouse")
