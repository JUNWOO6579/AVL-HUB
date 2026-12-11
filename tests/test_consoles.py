"""
가짜 믹서(로컬 UDP/TCP 소켓)를 띄워 각 드라이버가 보내는 바이트를 확인하는 테스트.
실제 하드웨어 동작을 보장하지는 않는다. 프로토콜 문서대로 패킷을 만드는지만 본다.

    python -m unittest discover -s tests -v
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from consoles import CONSOLE_REGISTRY, create_console_driver, osc  # noqa: E402
from consoles.allenheath import scene_recall_bytes  # noqa: E402
from consoles.faderlaw import db_to_norm, norm_to_db  # noqa: E402


class FakeUDP(asyncio.DatagramProtocol):
    def __init__(self, replies=None):
        self.rx = []
        self.replies = replies or {}

    def connection_made(self, transport):
        self.t = transport

    def datagram_received(self, data, addr):
        self.rx.append(data)
        a, _ = osc.decode(data)
        if a in self.replies:
            self.t.sendto(self.replies[a], addr)  # 보낸 포트로 답장 (X32/WING 동작과 같음)


async def fake_tcp(lines_to_send=b""):
    rx = bytearray()

    async def handler(r, w):
        if lines_to_send:
            w.write(lines_to_send)
            await w.drain()
        while True:
            d = await r.read(4096)
            if not d:
                break
            rx.extend(d)
    srv = await asyncio.start_server(handler, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1], rx


class Collector(list):
    def __call__(self, msg):
        self.append(msg)


class TestHelpers(unittest.TestCase):
    def test_osc_roundtrip(self):
        pkt = osc.encode("/ch/01/mix/fader", [0.5, 3, "abc"])
        self.assertEqual(len(pkt) % 4, 0)
        self.assertEqual(osc.decode(pkt), ("/ch/01/mix/fader", [0.5, 3, "abc"]))

    def test_osc_string_multiple_of_4_gets_nul(self):
        # "/abc" 는 4바이트 -> NUL 4개가 붙어야 함 (기존 _pack_osc 도 이건 맞게 했음)
        self.assertEqual(osc.encode("/abc")[:8], b"/abc\x00\x00\x00\x00")

    def test_fader_law(self):
        self.assertEqual(norm_to_db(0.75), 0.0)
        self.assertEqual(norm_to_db(1.0), 10.0)
        self.assertEqual(norm_to_db(0.0), float("-inf"))
        for p in (0.05, 0.1, 0.3, 0.6, 0.9):
            self.assertAlmostEqual(db_to_norm(norm_to_db(p)), p, places=6)

    def test_ah_scene_bytes(self):
        # SQ 문서 예: 씬 7, MIDI ch1 -> B0 00 00 C0 06
        self.assertEqual(scene_recall_bytes(0, 7), bytes.fromhex("B00000C006"))
        # Qu 문서 예: 씬 156, ch3 -> B2 00 01 C2 1B
        self.assertEqual(scene_recall_bytes(2, 156), bytes.fromhex("B20001C21B"))

    def test_registry_matches_ui(self):
        ui_ids = ["WING", "X32", "XR18", "DM3", "DM7", "CL_QL", "Rivage", "TF", "dLive", "SQ", "Qu",
                  "HD96", "PRO", "Quantum", "SD", "Vi", "Si"]
        for i in ui_ids:
            self.assertIn(i, CONSOLE_REGISTRY, i)

    def test_unknown_model_does_not_fallback_to_wing(self):
        d = create_console_driver("NOPE", "127.0.0.1")
        self.assertEqual(type(d).__name__, "UnsupportedConsole")


class TestUDPDrivers(unittest.IsolatedAsyncioTestCase):
    async def _udp(self, replies=None):
        loop = asyncio.get_running_loop()
        t, p = await loop.create_datagram_endpoint(lambda: FakeUDP(replies), local_addr=("127.0.0.1", 0))
        self.addAsyncCleanup(self._close, t)
        return p, t.get_extra_info("sockname")[1]

    async def _close(self, t):
        t.close()

    async def test_x32_feedback_and_commands(self):
        replies = {
            "/-show/name": osc.encode("/-show/name", ["Sunday"]),
            "/-show/showfile/scene/002/name": osc.encode("/-show/showfile/scene/002/name", ["Band"]),
        }
        fake, port = await self._udp(replies)
        d = create_console_driver("X32", "127.0.0.1", port)
        out = Collector(); d.bind_broadcast(out)
        await d.start()
        await asyncio.sleep(0.7)
        d.handle_fader("ch/3", 0.75)
        d.handle_mute("ch/3", 1)
        d.handle_mute("dca/2", 0)
        d.handle_recall("direct", 3)
        await asyncio.sleep(0.1)
        d.stop()
        msgs = [osc.decode(x) for x in fake.rx]
        self.assertIn(("/xremote", []), msgs)
        self.assertIn(("/ch/03/mix/fader", [0.75]), msgs)
        self.assertIn(("/ch/03/mix/on", [0]), msgs)
        self.assertIn(("/dca/2/on", [1]), msgs)
        self.assertIn(("/-action/goscene", [2]), msgs)
        meta = [m for m in out if m.get("type") == "metadata"][-1]
        self.assertEqual(meta["show_name"], "Sunday")  # 답장이 실제로 들어왔는지 (예전 버그)
        self.assertIn({"id": 3, "name": "Band"}, meta["snapshots"])
        self.assertTrue(any(m.get("type") == "console_status" and m["connected"] for m in out))

    async def test_xair_paths(self):
        fake, port = await self._udp()
        d = create_console_driver("XR18", "127.0.0.1", port)
        await d.start()
        d.handle_fader("main/1", 0.5)
        d.handle_recall("direct", 4)
        await asyncio.sleep(0.1)
        d.stop()
        msgs = [osc.decode(x) for x in fake.rx]
        self.assertIn(("/lr/mix/fader", [0.5]), msgs)
        self.assertIn(("/-snap/load", [4]), msgs)

    async def test_wing_nonblocking_recall(self):
        replies = {"/$ctl/lib/$active": osc.encode("/$ctl/lib/$active", ["I:/SNAP B.snap"])}
        fake, port = await self._udp(replies)
        d = create_console_driver("WING", "127.0.0.1", port, {"snapshot_names": ["SNAP A", "SNAP B", "SNAP C"]})
        out = Collector(); d.bind_broadcast(out)
        await d.start()
        self.assertEqual(d.current_idx, 2)  # $active 응답으로 현재 위치를 알아냄
        # 이벤트 루프가 막히지 않는지: 리콜 직후 다른 코루틴이 바로 돈다
        t0 = asyncio.get_running_loop().time()
        d.handle_recall("direct", 3)
        await asyncio.sleep(0)
        self.assertLess(asyncio.get_running_loop().time() - t0, 0.05)
        d.handle_fader("ch/1", 0.75)
        await asyncio.sleep(0.6)
        d.stop()
        msgs = [osc.decode(x) for x in fake.rx]
        acts = [m[1][0] for m in msgs if m[0] == "/$ctl/lib/$action"]
        self.assertEqual(acts, ["NEXT", "GO"])
        self.assertIn(("/ch/1/fdr", [0.0]), msgs)

    async def test_generic_osc(self):
        fake, port = await self._udp()
        d = create_console_driver("GENERIC_OSC", "127.0.0.1", port, {
            "fader": "/ch/{n}/fader", "fader_type": "db100", "mute": "/ch/{n}/mute",
            "paths": {"dca": "/dca/{n}"}, "recall": "/scene", "recall_offset": -1})
        await d.start()
        d.handle_fader("ch/2", 0.75)
        d.handle_mute("dca/1", 1)
        d.handle_recall("direct", 5)
        await asyncio.sleep(0.1)
        d.stop()
        msgs = [osc.decode(x) for x in fake.rx]
        self.assertIn(("/ch/2/fader", [0]), msgs)
        self.assertIn(("/dca/1/mute", [1]), msgs)
        self.assertIn(("/scene", [4]), msgs)


class TestTCPDrivers(unittest.IsolatedAsyncioTestCase):
    async def test_yamaha_rcp(self):
        srv, port, rx = await fake_tcp(
            b'OK devinfo productname "DM3"\n'
            b'NOTIFY set MIXER:Current/InCh/Fader/Level 2 0 -1000 "-10.00"\n'
            b'NOTIFY set MIXER:Current/InCh/Fader/On 2 0 0 "OFF"\n')
        d = create_console_driver("DM3", "127.0.0.1", port)
        out = Collector(); d.bind_broadcast(out)
        await d.start()
        d.handle_fader("ch/1", 0.75)
        d.handle_fader("ch/1", 0.0)
        d.handle_mute("ch/2", 1)
        d.handle_fader("main/1", 1.0)
        d.handle_recall("direct", 5)
        d.handle_recall("direct", 1003)
        await asyncio.sleep(0.6)
        d.stop(); srv.close()
        text = rx.decode()
        for line in ["set MIXER:Current/InCh/Fader/Level 0 0 0", "set MIXER:Current/InCh/Fader/Level 0 0 -32768",
                     "set MIXER:Current/InCh/Fader/On 1 0 0", "set MIXER:Current/St/Fader/Level 0 0 1000",
                     "ssrecall_ex scene_a 5", "ssrecall_ex scene_b 3"]:
            self.assertIn(line + "\n", text)
        self.assertIn({"type": "fader", "target": "ch/3", "value": 0.5}, out)
        self.assertIn({"type": "mute", "target": "ch/3", "value": 1}, out)

    async def test_yamaha_reconnect(self):
        d = create_console_driver("CL_QL", "127.0.0.1", 1)  # 아무도 안 듣는 포트
        d.CONNECT_TIMEOUT = 0.3
        await d.start()  # 예외 없이 돌아와야 함 (예전 DM3 는 이벤트 루프에서 2초 블로킹 connect)
        self.assertFalse(d.connected)
        d.handle_fader("ch/1", 0.5)  # 미연결 상태에서도 죽지 않음
        d.stop()

    async def test_ah_sq(self):
        srv, port, rx = await fake_tcp()
        d = create_console_driver("SQ", "127.0.0.1", port)
        await d.start()
        d.handle_mute("ch/1", 1)
        d.handle_fader("ch/1", 0.75)
        d.handle_recall("direct", 7)
        await asyncio.sleep(0.2)
        d.stop(); srv.close()
        b = bytes(rx)
        self.assertIn(bytes.fromhex("B063 00 B062 00 B006 00 B026 01".replace(" ", "")), b)  # 문서 예와 동일
        self.assertIn(bytes.fromhex("B06340B06200B00676B0265C"), b)  # 0 dB = 76 5C
        self.assertIn(bytes.fromhex("B00000C006"), b)

    async def test_ah_dlive(self):
        srv, port, rx = await fake_tcp()
        d = create_console_driver("dLive", "127.0.0.1", port, {"midi_channel": 1})
        await d.start()
        d.handle_mute("ch/1", 1)
        d.handle_mute("dca/1", 0)
        d.handle_fader("ch/1", 0.75)
        await asyncio.sleep(0.2)
        d.stop(); srv.close()
        b = bytes(rx)
        self.assertIn(bytes.fromhex("90007F900000"), b)
        self.assertIn(bytes.fromhex("94363F943600"), b)  # DCA 1 = N+4, CH 0x36
        self.assertIn(bytes.fromhex("B06300B06217B0066B"), b)  # 0 dB = 0x6B


class TestSoundcraftUi(unittest.IsolatedAsyncioTestCase):
    async def test_ui_ws(self):
        import websockets
        got = []

        async def handler(ws):
            await ws.send("3:::SETD^i.4.mix^0.25\n3:::SETD^i.4.mute^1")
            async for m in ws:
                got.append(m)
        srv = await websockets.serve(handler, "127.0.0.1", 0)
        port = list(srv.sockets)[0].getsockname()[1]
        d = create_console_driver("Ui", "127.0.0.1", port, {"show": "Default", "snapshot_names": ["Intro", "Talk"]})
        out = Collector(); d.bind_broadcast(out)
        await d.start()
        d.handle_fader("ch/1", 0.5)
        d.handle_mute("main/1", 1)
        d.handle_recall("direct", 2)
        await asyncio.sleep(0.3)
        d.stop(); srv.close()
        self.assertIn("3:::SETD^i.0.mix^0.5000", got)
        self.assertIn("3:::SETD^m.mute^1", got)
        self.assertIn("3:::LOADSNAPSHOT^Default^Talk", got)
        self.assertIn("3:::ALIVE", got)
        self.assertIn({"type": "fader", "target": "ch/5", "value": 0.25}, out)
        self.assertIn({"type": "mute", "target": "ch/5", "value": 1}, out)


if __name__ == "__main__":
    unittest.main()
