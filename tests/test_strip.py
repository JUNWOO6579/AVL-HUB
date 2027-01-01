"""채널 상세 파라미터(게인/EQ/다이내믹스/센드/미터) 가짜 믹서 테스트. 실기 동작은 보장하지 않는다."""
import asyncio
import json
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from consoles import create_console_driver, osc  # noqa: E402
from consoles.strip import Enum, Lin, Log  # noqa: E402
from mixer_api import handle_mixer_message  # noqa: E402
from test_consoles import Collector, FakeUDP, fake_tcp  # noqa: E402


class TestCodecs(unittest.TestCase):
    def test_lin_log_enum(self):
        self.assertAlmostEqual(Lin(-18, 18).to_wire(0), 0.5)
        self.assertAlmostEqual(Lin(-15, 15).from_wire(0.75), 7.5)
        self.assertAlmostEqual(Log(20, 20000).from_wire(Log(20, 20000).to_wire(1000)), 1000, places=6)
        self.assertAlmostEqual(Log(10, 0.3).to_wire(10), 0.0)  # X32 Q: 0 = 10, 1 = 0.3
        self.assertEqual(Enum([1.1, 2.0, 4.0]).to_wire(3.5), 2)


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send(self, s):
        self.sent.append(json.loads(s))


class TestStripUDP(unittest.IsolatedAsyncioTestCase):
    async def _udp(self, replies=None):
        loop = asyncio.get_running_loop()
        t, p = await loop.create_datagram_endpoint(lambda: FakeUDP(replies), local_addr=("127.0.0.1", 0))
        self.addAsyncCleanup(self._close, t)
        return p, t.get_extra_info("sockname")[1]

    async def _close(self, t):
        t.close()

    async def test_wing_strip(self):
        replies = {
            "/ch/2/eq/1g": osc.encode("/ch/2/eq/1g", ["3.0", 0.6, 3.0]),
            "/ch/2/name": osc.encode("/ch/2/name", ["Pastor"]),
            "/ch/2/dyn/on": osc.encode("/ch/2/dyn/on", ["ON", 1.0, 1]),
            "/ch/2/send/3/lvl": osc.encode("/ch/2/send/3/lvl", ["-10.0", 0.5, -10.0]),
        }
        fake, port = await self._udp(replies)
        d = create_console_driver("WING", "127.0.0.1", port)
        out = Collector(); d.bind_broadcast(out)
        await d.start()
        ws = FakeWS()
        await handle_mixer_message(d, {"type": "mixer_strip_get", "target": "ch/2"}, ws)
        await handle_mixer_message(d, {"type": "mixer_param_set", "target": "ch/2", "key": "eq2_freq", "value": 1200}, ws)
        await asyncio.sleep(0.3)
        d.stop()
        schema = ws.sent[0]
        self.assertEqual(schema["type"], "mixer_schema")
        keys = {p["key"] for p in schema["params"]}
        self.assertTrue({"trim", "eq1_gain", "dyn_thr", "send16_level", "pan"} <= keys)
        self.assertNotIn("gain", keys)  # WING 입력 게인은 소스 쪽이라 미노출
        params = {(m["key"]): m["value"] for m in out if m.get("type") == "mixer_param"}
        self.assertEqual(params["eq1_gain"], 3.0)
        self.assertEqual(params["name"], "Pastor")
        self.assertIs(params["dyn_on"], True)
        self.assertEqual(params["send3_level"], 0.5)
        msgs = [osc.decode(x) for x in fake.rx]
        self.assertIn(("/ch/2/eq/2f", [1200.0]), msgs)

    async def test_x32_strip_and_meters(self):
        blob = struct.pack("<i", 96) + struct.pack("<96f", *([1.0, 0.1] + [0.0] * 94))
        replies = {
            "/ch/05/preamp/trim": osc.encode("/ch/05/preamp/trim", [0.75]),
            "/headamp/004/gain": osc.encode("/headamp/004/gain", [0.5]),
            "/ch/05/dyn/ratio": osc.encode("/ch/05/dyn/ratio", [6]),
            "/meters": osc.encode("/meters/1", [blob]),
        }
        fake, port = await self._udp(replies)
        d = create_console_driver("X32", "127.0.0.1", port)
        out = Collector(); d.bind_broadcast(out)
        await d.start()
        d.request_strip("ch/5")
        d.set_param("ch/5", "eq1_gain", 7.5)
        d.set_param("ch/5", "mute", True)
        d.set_meters(True)
        await asyncio.sleep(0.3)
        d.stop()
        params = {m["key"]: m["value"] for m in out if m.get("type") == "mixer_param"}
        self.assertEqual(params["trim"], 9.0)
        self.assertEqual(params["gain"], 24.0)
        self.assertEqual(params["dyn_ratio"], 4.0)
        msgs = [osc.decode(x) for x in fake.rx]
        self.assertIn(("/ch/05/eq/1/g", [0.75]), msgs)
        self.assertIn(("/ch/05/mix/on", [0]), msgs)
        self.assertIn(("/meters", ["/meters/1"]), msgs)
        meters = [m for m in out if m.get("type") == "mixer_meters"]
        self.assertTrue(meters)
        self.assertEqual(meters[0]["values"]["ch/1"], 0.0)
        self.assertEqual(meters[0]["values"]["ch/2"], -20.0)
        self.assertEqual(meters[0]["values"]["ch/3"], -90.0)


    async def test_x32_color_and_dca(self):
        replies = {
            "/ch/01/config/color": osc.encode("/ch/01/config/color", [9]),  # RDi: 반전 빨강
            "/ch/02/config/color": osc.encode("/ch/02/config/color", [0]),  # OFF
            "/dca/3/fader": osc.encode("/dca/3/fader", [0.5]),
            "/dca/3/on": osc.encode("/dca/3/on", [0]),
            "/dca/3/config/name": osc.encode("/dca/3/config/name", ["Drums"]),
        }
        fake, port = await self._udp(replies)
        d = create_console_driver("X32", "127.0.0.1", port)
        out = Collector(); d.bind_broadcast(out)
        await d.start()
        d.request_names(["ch/1", "ch/2", "dca/3"])
        await asyncio.sleep(0.3)
        d.stop()
        params = {(m["target"], m["key"]): m["value"] for m in out if m.get("type") == "mixer_param"}
        self.assertEqual(params[("ch/1", "color")], "red")
        self.assertEqual(params[("ch/2", "color")], "")
        self.assertEqual(params[("dca/3", "name")], "Drums")
        self.assertIn({"type": "fader", "target": "dca/3", "value": 0.5}, out)
        self.assertIn({"type": "mute", "target": "dca/3", "value": 1}, out)

    async def test_wing_color(self):
        fake, port = await self._udp({"/ch/1/col": osc.encode("/ch/1/col", ["9", 0.7, 9])})
        d = create_console_driver("WING", "127.0.0.1", port)
        out = Collector(); d.bind_broadcast(out)
        await d.start()
        d.request_names(["ch/1"])
        await asyncio.sleep(0.3)
        d.stop()
        self.assertIn({"type": "mixer_param", "target": "ch/1", "key": "color", "value": "red"}, out)


class TestStripRCP(unittest.IsolatedAsyncioTestCase):
    async def test_yamaha_strip(self):
        srv, port, rx = await fake_tcp(
            b'OK get MIXER:Current/InCh/Label/Name 0 0 "Kick"\n'
            b'NOTIFY set MIXER:Current/InCh/ToMix/Level 0 2 -1000 "-10.00"\n'
            b'OK get MIXER:Current/InCh/ToSt/Pan 0 0 -63\n')
        d = create_console_driver("TF", "127.0.0.1", port)
        out = Collector(); d.bind_broadcast(out)
        d.strip_keys("ch/1")
        for k in ("name", "send3_level", "pan"):
            d._rcp_spec("ch/1", k)  # 응답 매핑 등록 (원래는 request_strip 이 함)
        await d.start()
        d.request_strip("ch/1")
        d.set_param("ch/1", "pan", 50)
        d.set_param("ch/1", "name", 'Ki"ck')
        await asyncio.sleep(0.4)
        d.stop(); srv.close()
        params = {m["key"]: m["value"] for m in out if m.get("type") == "mixer_param"}
        self.assertEqual(params["send3_level"], 0.5)
        self.assertEqual(params["pan"], 51)  # 50 -> 63단계 양자화(32) -> 51
        text = rx.decode()
        self.assertIn("get MIXER:Current/InCh/PEQ/On 0 0\n", text)
        self.assertIn("set MIXER:Current/InCh/ToSt/Pan 0 0 32\n", text)
        self.assertIn('set MIXER:Current/InCh/Label/Name 0 0 "Kick"\n', text)
        self.assertTrue(any(m.get("key") == "name" and m["value"] == "Kick" for m in out))

    async def test_unsupported_driver_basic_strip(self):
        d = create_console_driver("SQ", "127.0.0.1", 1)
        self.assertEqual([p["key"] for p in d.strip_schema("ch/1")], ["fader", "mute"])


if __name__ == "__main__":
    unittest.main()
