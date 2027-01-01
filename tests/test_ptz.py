import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ptz import PTZController  # noqa: E402


class PresetNumberTests(unittest.TestCase):
    def setUp(self):
        self.ptz = PTZController()
        self.addCleanup(self.ptz.close)
        self.sent = []
        self.ptz._send = lambda cam, body, table, label="": self.sent.append(body.hex())

    def test_same_number_as_controller(self):
        for n in (1, 2, 16):
            self.sent.clear()
            self.ptz.send_preset(1, n, {})
            self.ptz.store_preset(1, n, {})
            self.assertEqual(self.sent, [f"01043f02{n:02x}ff", f"01043f01{n:02x}ff"])

    def test_never_sends_terminator_as_number(self):
        self.ptz.send_preset(1, 300, {})
        self.assertEqual(self.sent, ["01043f02feff"])


if __name__ == "__main__":
    unittest.main()
