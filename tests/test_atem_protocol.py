"""자체 ATEM 프로토콜 구현을 가짜 스위처(로컬 UDP)로 시험한다. 실제 ATEM 실기 확인은 별도."""
import os
import socket
import struct
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import atem_protocol as ap  # noqa: E402
from video_switcher import AtemDriver  # noqa: E402

SESSION = 0x8021


class FakeAtem:
    """접속 수락 → 초기 상태(PrgI 2, PrvI 3, InCm) 전송 → 받은 패킷 기록."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self.received = []
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.stop.is_set():
            try:
                data, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            self.received.append(data)
            h = ap.parse_header(data)
            if h["flags"] & ap.FLAG_HELLO:
                payload = bytes([0x02, 0, 0, 0, 0, 0, 0, 0])
                self.sock.sendto(ap.build_header(ap.FLAG_HELLO, 12 + len(payload), h["session"]) + payload, addr)
            elif h["flags"] & ap.FLAG_ACK and h["ack_id"] == 0:
                body = (ap.command_block("PrgI", struct.pack(">BBH", 0, 0, 2))
                        + ap.command_block("PrvI", struct.pack(">BBHBBBB", 0, 0, 3, 0, 0, 0, 0))
                        + ap.command_block("InCm", bytes(4)))
                pkt = ap.build_header(ap.FLAG_RELIABLE, 12 + len(body), SESSION, 0, 1) + body
                self.sock.sendto(pkt, addr)

    def close(self):
        self.stop.set()
        self.thread.join(timeout=1)
        self.sock.close()


class TestAtemPackets(unittest.TestCase):
    def test_header_roundtrip(self):
        raw = ap.build_header(ap.FLAG_RELIABLE | ap.FLAG_ACK, 300, 0x1234, 7, 9)
        self.assertEqual(len(raw), 12)
        h = ap.parse_header(raw)
        self.assertEqual((h["flags"], h["length"], h["session"], h["ack_id"], h["packet_id"]),
                         (ap.FLAG_RELIABLE | ap.FLAG_ACK, 300, 0x1234, 7, 9))

    def test_hello_matches_known_bytes(self):
        self.assertEqual(ap.hello_packet().hex(), "101453ab00000000003a0000" + "0100000000000000")

    def test_iter_commands(self):
        body = ap.command_block("PrgI", b"\x00\x00\x00\x04") + ap.command_block("InCm", b"\x00" * 4)
        self.assertEqual([n for n, _ in ap.iter_commands(body)], ["PrgI", "InCm"])


class TestAtemWithFakeSwitcher(unittest.TestCase):
    def setUp(self):
        self.fake = FakeAtem()

    def tearDown(self):
        self.fake.close()

    def test_connect_state_ack_and_cut(self):
        drv = AtemDriver()
        self.assertTrue(drv.connect("127.0.0.1", self.fake.port))
        self.assertEqual(drv.get_inputs(), (2, 3))
        # 신뢰 패킷(번호 1)에 ACK 를 보냈는지
        acks = [ap.parse_header(d) for d in self.fake.received]
        self.assertTrue(any(h["flags"] & ap.FLAG_ACK and h["ack_id"] == 1 and h["session"] == SESSION for h in acks))
        # CUT 4 → CPgI 명령
        self.assertTrue(drv.set_program(4))
        time.sleep(0.2)
        last = self.fake.received[-1]
        h = ap.parse_header(last)
        self.assertTrue(h["flags"] & ap.FLAG_RELIABLE)
        self.assertEqual(h["session"], SESSION)
        name, body = next(ap.iter_commands(last[12:h["length"]]))
        self.assertEqual(name, "CPgI")
        self.assertEqual(struct.unpack(">BBH", body), (0, 0, 4))
        drv.disconnect()
        self.assertFalse(drv.is_connected())

    def test_no_switcher_returns_false(self):
        drv = AtemDriver()
        drv.client = None
        self.assertFalse(drv.set_program(1))


if __name__ == "__main__":
    unittest.main()
