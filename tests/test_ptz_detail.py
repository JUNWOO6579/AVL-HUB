import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_devices import FakeCamera  # noqa: E402
from ptz import PTZController  # noqa: E402
from ptz_detail import GROUPS, ITEMS, PTZDetail  # noqa: E402


class DetailTests(unittest.TestCase):
    def setUp(self):
        self.ptz = PTZController()
        self.addCleanup(self.ptz.close)
        self.detail = PTZDetail(self.ptz)

    def camera(self, **kw):
        cam = FakeCamera(**kw)
        self.addCleanup(cam.close)
        return cam, {"1": {"ip": "127.0.0.1", "port": cam.port, "proto": cam.proto}}

    def test_read_all_groups(self):
        for proto in ("raw", "sony"):
            cam, table = self.camera(proto=proto)
            for g in GROUPS:
                res = self.detail.read(1, g, table)
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["values"], {k: cam.values[k] for k, i in ITEMS.items() if i.group == g})

    def test_reading_sends_only_inquiries(self):
        cam, table = self.camera()
        for g in GROUPS:
            self.detail.read(1, g, table)
        self.assertTrue(all(p[:2] == b"\x81\x09" for _, p in cam.received))

    def test_set_reads_back(self):
        cam, table = self.camera()
        self.detail.set(1, "ae_mode", 3, table)
        cam.received.clear()
        res = self.detail.set(1, "shutter", 0x12, table)
        self.assertEqual((res["ok"], res["value"]), (True, 0x12))
        self.assertEqual(cam.received[0][1].hex(), "8101044a00000102ff")

    def test_wire_format(self):
        for key, value, want in (("wb_mode", 0x20, "01043520"), ("color_temp", 0x2A, "010420020a"), ("r_gain", 200, "01044300000c08"),
                                 ("saturation", 9, "01044900000009"), ("nr3d", 5, "01045405"), ("flicker", 1, "01042301"),
                                 ("flip_h", 2, "01046102"), ("af_zone", 1, "0104aa01")):
            self.assertEqual(ITEMS[key].encode(value).hex(), want)

    def test_refusals_are_reported(self):
        cam, table = self.camera(unsupported={"wdr"})
        self.assertEqual(self.detail.read(1, "exposure", table)["unsupported"], ["wdr"])
        res = self.detail.set(1, "wdr", 3, table)
        self.assertFalse(res["ok"])
        self.assertIn("doesn't support", res["message"])
        res = self.detail.set(1, "iris", 3, table)  # 자동 노출이라 실행 불가
        self.assertFalse(res["ok"])
        self.assertIn("current mode", res["message"])
        sent = len(cam.received)
        for key, value in (("iris", 99), ("ae_mode", 7), ("nope", 1), ("iris", None)):
            self.assertFalse(self.detail.set(1, key, value, table)["ok"])
        self.assertEqual(len(cam.received), sent)

    def test_silent_camera(self):
        _, table = self.camera(mute=True)
        start = time.time()
        res = self.detail.read(1, "exposure", table)
        self.assertLess(time.time() - start, 2)
        self.assertFalse(res["ok"])
        res = self.detail.set(1, "contrast", 5, table)
        self.assertTrue(res["ok"])
        self.assertIn("couldn't be confirmed", res["message"])

    def test_inverted_control(self):
        cam, table = self.camera()
        table["1"].update(inv_pan=True, inv_tilt=True)
        for d, want in (("upleft", "0202"), ("right", "0103"), ("down", "0301"), ("stop", "0303")):
            cam.received.clear()
            self.ptz.move(1, d, 5, table)
            time.sleep(0.05)
            self.assertEqual(cam.received[0][1].hex(), f"810106010505{want}ff")


if __name__ == "__main__":
    unittest.main()
