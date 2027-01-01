import os
import socket
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ptz_check as c  # noqa: E402


class FakeCamera:
    """받은 질의에 응답하는 가짜 카메라. 받은 패킷은 received 에 남는다"""

    def __init__(self, proto):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.proto = proto
        self.received = []
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(2048)
            except OSError:
                return
            self.received.append(data)
            if self.proto == "raw" and data[0] == 0x81:
                self.sock.sendto(bytes.fromhex("905002FF"), addr)
            elif self.proto == "sony" and data[:2] == b"\x01\x10":
                self.sock.sendto(b"\x01\x11\x00\x04" + data[4:8] + bytes.fromhex("905002FF"), addr)


class CheckTests(unittest.TestCase):
    def camera(self, proto):
        cam = FakeCamera(proto)
        self.addCleanup(cam.sock.close)
        return cam

    def test_reply_parsing(self):
        self.assertTrue(c.is_visca_reply(bytes.fromhex("905002FF"), "raw"))
        self.assertTrue(c.is_visca_reply(bytes.fromhex("906002FF"), "raw"))
        self.assertFalse(c.is_visca_reply(bytes.fromhex("81090400FF"), "raw"))
        self.assertFalse(c.is_visca_reply(b"", "raw"))
        self.assertFalse(c.is_visca_reply(bytes.fromhex("905002FF"), "sony"))

    def test_finds_correct_proto(self):
        for proto in ("raw", "sony"):
            cam = self.camera(proto)
            with mock.patch.object(c, "CANDIDATES", [(cam.port, "raw"), (cam.port, "sony")]):
                wrong = "sony" if proto == "raw" else "raw"
                res = c.check_camera("127.0.0.1", cam.port, wrong)
            self.assertTrue(res["ok"])
            self.assertEqual((res["port"], res["proto"]), (cam.port, proto))

    def test_only_inquiries_are_sent(self):
        cam = self.camera("raw")
        c.probe_visca("127.0.0.1", [(cam.port, "raw"), (cam.port, "sony")], 0.4)
        self.assertTrue(cam.received)
        for pkt in cam.received:
            body = pkt[8:] if pkt[:2] == b"\x01\x10" else pkt
            self.assertEqual(body[:2], b"\x81\x09")  # 09 = 질의, 01 = 명령

    def test_failure_messages(self):
        import ipaddress
        self.assertIn("IP", c.check_camera("abc")["message"])
        nets = [("192.168.219.50", ipaddress.ip_network("192.168.219.0/24"))]
        with mock.patch.object(c, "probe_visca", return_value=[]), \
                mock.patch.object(c, "local_networks", return_value=nets), \
                mock.patch.object(c, "_web_open", return_value=False):
            self.assertIn("subnets", c.check_camera("192.168.218.163")["message"])
            self.assertIn("power", c.check_camera("192.168.219.163")["message"])
            self.assertTrue(c.check_camera("192.168.219.163", ping=lambda ip: True)["reachable"])


if __name__ == "__main__":
    unittest.main()
