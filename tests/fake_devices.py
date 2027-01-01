"""테스트와 화면 확인용 가짜 장비. 직접 실행하면 카메라(UDP 52381)와 ATEM(UDP 9910)을 흉내 낸다"""
import os
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ptz_detail import ITEMS  # noqa: E402


class FakeCamera:
    """VISCA 질의/명령에 답하고 값을 기억한다. unsupported 항목에는 오류로 답한다"""

    def __init__(self, port=0, proto="raw", unsupported=(), mute=False):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", port))
        self.port, self.proto, self.mute = self.sock.getsockname()[1], proto, mute
        self.values = {k: (i.choices[0] if i.choices else (i.lo + i.hi) // 2) for k, i in ITEMS.items()}
        self.unsupported, self.received = set(unsupported), []
        threading.Thread(target=self.run, daemon=True).start()

    def reply(self, body: bytes):
        for key, item in ITEMS.items():
            if body == item.inq:
                if key in self.unsupported:
                    return [b"\x90\x60\x02\xFF"]
                v = self.values[key]
                n = {"n2": 2, "n4": 4}.get(item.kind)
                data = bytes([v]) if n is None else bytes((v >> 4 * i) & 15 for i in reversed(range(n)))
                return [b"\x90\x50" + data + b"\xFF"]
            if body.startswith(item.set) and item.decode(body[len(item.set):]) is not None:
                if key in self.unsupported:
                    return [b"\x90\x60\x02\xFF"]
                if key in ("iris", "shutter", "gain") and self.values["ae_mode"] == 0:
                    return [b"\x90\x41\xFF", b"\x90\x61\x41\xFF"]
                self.values[key] = item.decode(body[len(item.set):])
        return [b"\x90\x41\xFF", b"\x90\x51\xFF"]

    def run(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(2048)
            except OSError:
                return
            head = b""
            if self.proto == "sony":
                head, data = data[:8], data[8:]
            self.received.append((head, data))
            if self.mute:
                continue
            for r in self.reply(data[1:-1]):
                if head:
                    r = b"\x01\x11" + struct.pack(">H", len(r)) + head[4:] + r
                self.sock.sendto(r, addr)

    def close(self):
        self.sock.close()


def name_block(src, long, short, port, avail=0x13, me=1):
    return (struct.pack(">H", src) + long.encode().ljust(20, b"\0") + short.encode().ljust(4, b"\0")
            + bytes([1, 0, 0, 2, 0, 2, port, 0, avail, me]))


class FakeAtem:
    """ATEM Mini 비슷한 구성 (키 1, DSK 1, AUX 1, 펌웨어 2.30). 받은 명령은 received 에 남는다"""

    SESSION = 0x8001

    def __init__(self, host="127.0.0.1", port=9910):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((host, port))
        self.peer, self.pid, self.received = None, 0, []
        top = bytearray(28)
        top[0], top[1], top[2], top[3], top[9] = 1, 14, 1, 1, 1
        self.names = {0: ("Black", "Blk", 1), 1: ("강단", "CAM1", 0), 2: ("찬양팀", "CAM2", 0), 3: ("풀샷", "CAM3", 0),
                      4: ("자막 PC", "PC", 0), 1000: ("Color Bars", "Bars", 2), 2001: ("Color 1", "Col1", 3),
                      3010: ("Media Player 1", "MP1", 4), 3011: ("Media Player 1 Key", "MP1K", 5)}
        kedv = bytearray(60)
        struct.pack_into(">BBxxIIii", kedv, 0, 0, 0, 300, 300, 10400, -5850)
        self.state = {
            "_ver": [struct.pack(">HH", 2, 30)], "_top": [bytes(top)], "_MeC": [bytes([0, 1, 0, 0])],
            "VidM": [bytes([13, 0, 0, 0])],
            "InPr": [name_block(i, n, s, p, 0x13, 0 if p == 5 else 1) for i, (n, s, p) in self.names.items()],
            "PrgI": [struct.pack(">BxH", 0, 1)], "PrvI": [struct.pack(">BxHxxxx", 0, 2)],
            "TrSS": [bytes([0, 0, 1, 0, 1, 0, 0, 0])], "TrPs": [bytes(8)],
            "TMxP": [bytes([0, 60, 0, 0])], "TDpP": [struct.pack(">BBH", 0, 30, 2001)],
            "TWpP": [bytes([0, 45, 7]) + bytes(17)], "TDvP": [bytes([0, 30]) + bytes(18)],
            "FtbP": [bytes([0, 60, 0, 0])], "FtbS": [bytes(4)],
            "KeOn": [bytes(4)], "KeBP": [struct.pack(">BBBBBBHH", 0, 0, 3, 0, 1, 0, 3, 0) + bytes(10)],
            "KeLm": [struct.pack(">BBBxHHBxxx", 0, 0, 0, 500, 700, 0)], "KeDV": [bytes(kedv)],
            "DskB": [struct.pack(">BxHHxx", 0, 3010, 3011)],
            "DskP": [struct.pack(">BBBBHHB", 0, 0, 30, 1, 0, 1000, 0) + bytes(11)], "DskS": [bytes(8)],
            "AuxS": [struct.pack(">BxH", 0, 1)],
        }
        threading.Thread(target=self.run, daemon=True).start()

    def packet(self, flags, body=b"", ack=0, pid=0):
        return struct.pack(">HHHHHH", flags << 11 | 12 + len(body), self.SESSION, ack, 0, 0, pid) + body

    def push(self, *cmds):
        self.pid += 1
        body = b"".join(struct.pack(">HH4s", 8 + len(p), 0, n.encode()) + p for n, p in cmds)
        self.sock.sendto(self.packet(1, body, pid=self.pid), self.peer)

    def run(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(2048)
            except OSError:
                return
            flags = data[0] >> 3
            if flags & 2:
                self.peer, self.pid = addr, 0
                self.sock.sendto(self.packet(2, bytes([2, 0, 0, 0, 0, 0, 0, 0])), addr)
            elif flags & 16 and self.pid == 0:
                for name, blocks in self.state.items():
                    for b in blocks:
                        self.push((name, b))
                self.push(("InCm", bytes(4)))
                threading.Thread(target=self.ping, args=(addr,), daemon=True).start()
            elif flags & 1 and len(data) > 12:
                n = struct.unpack(">H", data[12:14])[0]
                name, body = data[16:20].decode(), data[20:12 + n]
                self.received.append((name, body, struct.unpack(">H", data[10:12])[0]))
                self.sock.sendto(self.packet(16, ack=self.received[-1][2]), addr)
                self.apply(name, body)

    def ping(self, addr):
        while self.peer == addr:
            time.sleep(0.5)
            try:
                self.pid += 1
                self.sock.sendto(self.packet(1, pid=self.pid), addr)
            except OSError:
                return

    def change(self, name, i, edits):
        b = bytearray(self.state[name][i])
        for off, val in edits.items():
            b[off:off + len(val)] = val
        self.state[name][i] = bytes(b)
        self.push((name, bytes(b)))

    def apply(self, name, b):
        if name == "CPvI": self.change("PrvI", 0, {2: b[2:4]})
        elif name == "CPgI": self.change("PrgI", 0, {2: b[2:4]})
        elif name in ("DCut", "DAut"):
            pgm, pvw = self.state["PrgI"][0][2:4], self.state["PrvI"][0][2:4]
            self.change("PrgI", 0, {2: pvw}); self.change("PrvI", 0, {2: pgm})
        elif name == "CTTp": self.change("TrSS", 0, {1: b[2:3], 3: b[2:3]} if b[0] & 1 else {2: b[3:4], 4: b[3:4]})
        elif name == "CTMx": self.change("TMxP", 0, {1: b[1:2]})
        elif name == "CTWp" and b[1] & 2: self.change("TWpP", 0, {2: b[4:5]})
        elif name == "FtbA": self.change("FtbS", 0, {1: bytes([1 - self.state["FtbS"][0][1]])})
        elif name == "CKOn": self.change("KeOn", 0, {2: b[2:3]})
        elif name == "CKTp": self.change("KeBP", 0, {2: b[3:4]})
        elif name == "CKeF": self.change("KeBP", 0, {6: b[2:4]})
        elif name == "CKDV" and b[3] & 15: self.change("KeDV", 0, {4: b[8:24]})
        elif name == "CDsL": self.change("DskS", 0, {1: b[1:2]})
        elif name == "CDsG" and b[0] & 1: self.change("DskP", 0, {3: b[2:3]})
        elif name == "CInL":
            i = list(self.names).index(struct.unpack(">H", b[2:4])[0])
            self.change("InPr", i, {2: b[4:24]} if b[0] & 1 else {22: b[24:28]})

    def close(self):
        self.peer = None
        self.sock.close()


if __name__ == "__main__":
    FakeCamera(52381, unsupported={"wdr", "gain_limit"})
    FakeAtem()
    print("가짜 카메라 127.0.0.1:52381, 가짜 ATEM 127.0.0.1:9910")
    threading.Event().wait()
