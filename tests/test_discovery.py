import socket
import struct
import unittest

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import discovery as d  # noqa: E402


def osc(addr, *strs):
    def pad(b):
        b += b"\x00"
        while len(b) % 4:
            b += b"\x00"
        return b
    return pad(addr.encode()) + pad(("," + "s" * len(strs)).encode()) + b"".join(pad(s.encode()) for s in strs)


class ParserTests(unittest.TestCase):
    def test_wing(self):
        info = d.parse_wing_reply(b"WING,192.168.1.20,PGM,ngc-full,1234,3.0.5")
        self.assertEqual(info["ip"], "192.168.1.20")
        self.assertEqual(info["name"], "PGM")
        self.assertIsNone(d.parse_wing_reply(b"hello"))

    def test_xinfo(self):
        info = d.parse_xinfo_reply(osc("/xinfo", "192.168.1.30", "FOH", "X32", "4.06"))
        self.assertEqual(info["model"], "X32")
        self.assertEqual(d._xinfo_console_type("XR18", 10024), ("Behringer", "XR18"))
        self.assertEqual(d._xinfo_console_type("M32C", 10023), ("Midas", "M32"))

    def test_visca_enq(self):
        f = d.parse_visca_enq(b"\x02MAC:08-00-46-aa-bb-cc\xffINFO:\xffMODEL:IPCARD\xffIPADR:192.168.0.100\xff"
                              b"MASK:255.255.255.0\xffNAME:CAM1\xff\x03")
        self.assertEqual(f["IPADR"], "192.168.0.100")
        self.assertEqual(f["NAME"], "CAM1")

    def test_artpoll_reply(self):
        pkt = bytearray(239)
        pkt[0:8] = b"Art-Net\x00"
        pkt[8:10] = struct.pack("<H", 0x2100)
        pkt[10:14] = socket.inet_aton("2.0.0.5")
        pkt[26:31] = b"Node1"
        pkt[44:52] = b"DMX Node"
        info = d.parse_artpoll_reply(bytes(pkt))
        self.assertEqual(info["ip"], "2.0.0.5")
        self.assertEqual(info["short"], "Node1")
        self.assertEqual(d.ARTPOLL[:8], b"Art-Net\x00")
        self.assertEqual(d.ARTPOLL[8:10], b"\x00\x20")

    def test_wsd(self):
        xml = (b'<s:Envelope><s:Body><d:ProbeMatches><d:ProbeMatch>'
               b'<d:Scopes>onvif://www.onvif.org/name/PTZ%20Cam onvif://www.onvif.org/hardware/HX-20</d:Scopes>'
               b'<d:XAddrs>http://192.168.1.50/onvif/device_service</d:XAddrs>'
               b'</d:ProbeMatch></d:ProbeMatches></s:Body></s:Envelope>')
        info = d.parse_wsd(xml)
        self.assertEqual(info["ip"], "192.168.1.50")
        self.assertEqual(info["name"], "PTZ Cam")
        self.assertEqual(info["model"], "HX-20")

    def test_mdns(self):
        svc = "_blackmagic._tcp.local"
        inst = "ATEM Mini Pro." + svc
        host = "atem.local"

        def rr(name, rtype, rdata):
            return d._dns_name(name) + struct.pack(">HHIH", rtype, 1, 120, len(rdata)) + rdata
        txt = b"".join(bytes([len(x)]) + x for x in (b"class=AtemSwitcher", b"name=ATEM Mini Pro"))
        pkt = struct.pack(">HHHHHH", 0, 0x8400, 0, 1, 0, 3)
        pkt += rr(svc, 12, d._dns_name(inst))
        pkt += rr(inst, 33, struct.pack(">HHH", 0, 0, 9910) + d._dns_name(host))
        pkt += rr(inst, 16, txt)
        pkt += rr(host, 1, socket.inet_aton("192.168.1.40"))
        rec = d.parse_mdns(pkt)
        self.assertEqual(rec["ptr"], [(svc, inst)])
        self.assertEqual(rec["a"][host], "192.168.1.40")
        self.assertEqual(rec["srv"][inst], (host, 9910))
        self.assertEqual(d._bmd_kind(rec["txt"][inst], svc, "video"), "switcher")
        q = d.build_mdns_query([svc])
        self.assertEqual(struct.unpack(">H", q[4:6])[0], 1)

    def test_title_guess(self):
        self.assertEqual(d._guess_from_title("Soundcraft Ui24R")[0], "mixer")
        self.assertIsNone(d._guess_from_title("Router"))


class ScanTests(unittest.TestCase):
    def test_scan_runs(self):
        res = d.scan(seconds=0.5, port_scan=True)
        self.assertTrue(res["ok"])
        self.assertIsInstance(res["devices"], list)


if __name__ == "__main__":
    unittest.main()
