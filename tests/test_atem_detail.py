import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_devices import FakeAtem  # noqa: E402
from atem_detail import fit_utf8  # noqa: E402

try:
    import PyATEMMax  # noqa: F401
except ImportError:
    PyATEMMax = None


class NameTests(unittest.TestCase):
    def test_korean_name_is_not_cut_in_half(self):
        self.assertEqual(fit_utf8("가나다라마바사", 20), "가나다라마바".encode() + b"\0\0")
        self.assertEqual(fit_utf8("강단", 4), "강".encode() + b"\0")


@unittest.skipUnless(PyATEMMax, "PyATEMMax 가 없어 건너뜀")
class AtemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from video_switcher import AtemDriver
        cls.atem = FakeAtem()
        cls.driver = AtemDriver()
        assert cls.driver.connect("127.0.0.1")
        cls.d = cls.driver.detail

    @classmethod
    def tearDownClass(cls):
        cls.driver.disconnect()
        cls.atem.close()

    def sent(self, key, value=None, n=0):
        self.atem.received.clear()
        self.d.execute(key, value, n)
        for _ in range(100):
            if self.atem.received:
                time.sleep(0.03)
                return self.atem.received[0][0], self.atem.received[0][1].hex()
            time.sleep(0.01)
        self.fail("명령이 도착하지 않음")

    def test_initial_state(self):
        s = self.d.snapshot()
        self.assertEqual((s["fps"], s["has_dve"], len(s["usk"]), len(s["dsk"]), len(s["aux"])), (60, True, 1, 1, 1))
        self.assertEqual(s["inputs"][4]["long"], "자막 PC")
        self.assertEqual((s["usk"][0]["size"], s["usk"][0]["x"], s["usk"][0]["y"]), (0.3, 10.4, -5.85))
        self.assertEqual((s["dsk"][0]["fill"], s["dsk"][0]["premult"], s["dsk"][0]["gain"]), (3010, True, 100))

    def test_wire_format(self):
        for args, want in (
            (("pvw", 3), ("CPvI", "00000003")), (("style", 2), ("CTTp", "01000200")), (("next", 3), ("CTTp", "02000003")),
            (("mix_rate", 90), ("CTMx", "005a0000")), (("dip_input", 2001), ("CTDp", "0200000007d10000")),
            (("wipe_softness", 25), ("CTWp", "0020000000000000000000000" + "9c4" + "0" * 12)),
            (("ftb_rate", 50), ("FtbC", "01003200")), (("usk_type", 0), ("CKTp", "0100000000000000")),
            (("usk_clip", 12.5), ("CKLm", "02000000007d000000000000")), (("dsk_clip", 12.5), ("CDsG", "02000000007d000000000000")),
            (("dsk_auto",), ("DDsA", "00000000")), (("dsk_key", 3011), ("CDsC", "00000bc3")), (("aux", 2), ("CAuS", "01000002")),
        ):
            self.assertEqual(self.sent(*args), want)

    def test_pip(self):
        name, body = self.sent("usk_pip", {"size": 0.25, "x": -8, "y": 4.5})
        self.assertEqual((name, len(body) // 2), ("CKDV", 64))
        self.assertEqual(body[:48], "0000000f" "00000000" "000000fa" "000000fa" "ffffe0c0" "00001194")
        self.assertEqual(self.d.snapshot()["usk"][0]["x"], -8)

    def test_state_follows_switcher(self):
        self.sent("name_long", "성가대", 3)
        self.assertEqual(next(i for i in self.d.snapshot()["inputs"] if i["id"] == 3)["long"], "성가대")
        self.sent("dsk_onair", True)
        self.assertTrue(self.d.snapshot()["dsk"][0]["onair"])

    def test_bad_values_are_not_sent(self):
        self.atem.received.clear()
        for key, value, n in (("pvw", 77, 0), ("next", 0, 0), ("next", 8, 0), ("mix_rate", 0, 0), ("usk_onair", 1, 3),
                              ("aux", 1, 5), ("name_long", " ", 1), ("nope", 1, 0)):
            with self.assertRaises(ValueError):
                self.d.execute(key, value, n)
        time.sleep(0.05)
        self.assertEqual(self.atem.received, [])


if __name__ == "__main__":
    unittest.main()
