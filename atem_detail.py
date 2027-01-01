"""
ATEM 세부 설정 (관리자 화면 > 비디오 스위처 메뉴 > 세부 설정)

ATEM 연결(통신) 은 밖에서 맡는다: 받은 명령 블록을 on_command(이름, 데이터) 로 넘겨 주고, 보낼 때는
생성할 때 받은 send(이름, 데이터) 를 부른다. 지금은 for_pyatemmax() 로 PyATEMMax 연결에 붙인다.
PyATEMMax 에서 연결만 빌리고 상태 해석과 명령 생성을 직접 하는 이유는 두 가지다.
  - PyATEMMax 1.0b9 의 일부 기능이 맞지 않음: 최신 펌웨어의 _top(장비 구성), DSK 키 소스(항상 1번으로 감),
    전환에 포함할 레이어 묶음, 새 입력 번호가 섞인 상태
  - 라이브러리 송신 버퍼를 통신 스레드와 같이 쓰면 ACK 와 명령이 섞일 수 있음
바이트 배치는 atem-connection(Sofie) 과 PyATEMMax 를 서로 대조했다. M/E 1 만 다룬다.
"""
import struct
import threading

WATCHED = ("_ver", "_top", "_MeC", "VidM", "InPr", "PrgI", "PrvI", "TrSS", "TrPs", "TMxP", "TDpP", "TWpP", "TDvP",
           "FtbP", "FtbS", "KeOn", "KeBP", "KeLm", "KeDV", "DskB", "DskP", "DskS", "AuxS")

V8_0_1 = (2, 29)
V8_1_1 = (2, 30)

# VidM 번호 -> 초당 프레임 (전환 시간은 프레임 단위)
FPS = {0: 30, 1: 25, 2: 30, 3: 25, 4: 50, 5: 60, 6: 25, 7: 30, 8: 24, 9: 24, 10: 25, 11: 30, 12: 50, 13: 60,
       14: 24, 15: 24, 16: 25, 17: 30, 18: 50, 19: 60, 20: 24, 21: 24, 22: 25, 23: 30, 24: 50, 25: 60, 26: 30, 27: 60}


def _u16(b, o): return struct.unpack_from(">H", b, o)[0]
def _i32(b, o): return struct.unpack_from(">i", b, o)[0]
def _text(b): return b.split(b"\0")[0].decode("utf-8", "ignore")


def fit_utf8(text: str, size: int) -> bytes:
    """글자가 중간에서 잘리지 않게 size 바이트 안으로 자르고 0 으로 채운다 (한글 1자 = 3바이트)"""
    return text.encode("utf-8")[:size].decode("utf-8", "ignore").encode("utf-8").ljust(size, b"\0")


class AtemDetail:
    def __init__(self, send):
        self._send = send
        self.version = (2, 30)
        self.top = {"dsk": 0, "aux": 0, "dve": 0}
        self.usk_count = 0
        self.fps = 30
        self.inputs, self.aux, self.ftb = {}, {}, {}
        self.trans, self.usk, self.dsk = {}, {}, {}
        self.pgm = self.pvw = None
        self.revision = 0

    @classmethod
    def for_pyatemmax(cls, sw):
        lock = threading.Lock()

        def send(name: str, payload: bytes):
            with lock:
                sw._localPacketIdCounter += 1
                head = struct.pack(">HHHHHH", 0x0800 | 20 + len(payload), sw.sessionID, 0, 0, 0,
                                   sw._localPacketIdCounter & 0xFFFF)
                sw._udp.write(head + struct.pack(">HH4s", 8 + len(payload), 0, name.encode("ascii")) + payload)

        detail = cls(send)

        def wrap(cmd):
            original = sw._cmdHandlers[cmd]["callback"] if cmd in sw._cmdHandlers else lambda _: sw._read2InBuf()

            def callback(name):
                try:
                    original(name)
                finally:  # 라이브러리가 모르는 값이라 예외를 내도 받은 데이터는 버퍼에 그대로 있다
                    detail.on_command(name, bytes(sw._inBuf[:]))
            sw._cmdHandlers[cmd] = {"callback": callback}

        for cmd in WATCHED:
            wrap(cmd)
        return detail

    # ---------------- 상태 해석 ----------------
    def on_command(self, cmd: str, data: bytes):
        """스위처가 보낸 명령 블록 하나. 모르는 명령이나 짧은 데이터는 무시한다"""
        if cmd in WATCHED:
            try:
                self._feed(cmd, data)
            except (struct.error, IndexError):
                pass

    def _feed(self, cmd: str, b: bytes):
        if cmd == "_ver":
            self.version = (_u16(b, 0), _u16(b, 2))
        elif cmd == "_top":
            off = 1 if self.version >= V8_1_1 else 0
            self.top = {"dsk": b[2], "aux": b[3], "dve": b[8 + off]}
        elif cmd == "_MeC":
            if b[0] == 0:
                self.usk_count = b[1]
        elif cmd == "VidM":
            self.fps = FPS.get(b[0], 30)
        elif cmd == "InPr":
            self.inputs[_u16(b, 0)] = {"long": _text(b[2:22]), "short": _text(b[22:26]), "port": b[32],
                                       "avail": b[34], "me": b[35]}
        elif cmd in ("DskB", "DskP", "DskS"):
            d = self.dsk.setdefault(b[0], {})
            if cmd == "DskB":
                d.update(fill=_u16(b, 2), key=_u16(b, 4))
            elif cmd == "DskP":
                d.update(tie=bool(b[1] & 1), rate=b[2], premult=bool(b[3] & 1), clip=_u16(b, 4) / 10,
                         gain=_u16(b, 6) / 10, invert=bool(b[8] & 1))
            else:
                d.update(onair=bool(b[1] & 1), moving=bool(b[2] & 1))
        elif cmd == "AuxS":
            self.aux[b[0]] = _u16(b, 2)
        elif b[0] != 0:
            return  # 아래는 모두 b[0] = M/E 번호
        elif cmd == "PrgI":
            self.pgm = _u16(b, 2)
        elif cmd == "PrvI":
            self.pvw = _u16(b, 2)
        elif cmd == "TrSS":
            # 3, 4 바이트가 '다음 전환' 설정. 전환 중에 바꾸면 1, 2 바이트(지금 전환)와 다르다
            self.trans.update(style=b[3], next=b[4])
        elif cmd == "TrPs":
            self.trans.update(moving=bool(b[1] & 1))
        elif cmd == "TMxP":
            self.trans.update(mix_rate=b[1])
        elif cmd == "TDpP":
            self.trans.update(dip_rate=b[1], dip_input=_u16(b, 2))
        elif cmd == "TWpP":
            self.trans.update(wipe_rate=b[1], wipe_pattern=b[2], wipe_width=_u16(b, 4) / 100,
                              wipe_softness=_u16(b, 10) / 100, wipe_reverse=bool(b[16] & 1))
        elif cmd == "TDvP":
            self.trans.update(dve_rate=b[1])
        elif cmd == "FtbP":
            self.ftb.update(rate=b[1])
        elif cmd == "FtbS":
            self.ftb.update(black=bool(b[1] & 1), moving=bool(b[2] & 1))
        else:
            k = self.usk.setdefault(b[1], {})
            if cmd == "KeOn":
                k.update(onair=bool(b[2] & 1))
            elif cmd == "KeBP":
                k.update(type=b[2], fill=_u16(b, 6), key=_u16(b, 8))
            elif cmd == "KeLm":
                k.update(premult=bool(b[2] & 1), clip=_u16(b, 4) / 10, gain=_u16(b, 6) / 10, invert=bool(b[8] & 1))
            elif cmd == "KeDV":
                k.update(size=_i32(b, 4) / 1000, x=_i32(b, 12) / 1000, y=_i32(b, 16) / 1000, border=bool(b[24] & 1))
        self.revision += 1

    def snapshot(self) -> dict:
        def rows(table, count):
            return [{"n": i, **table[i]} for i in sorted(table.copy()) if i < count]
        inputs = sorted(self.inputs.copy().items())
        return {
            "fps": self.fps, "pgm": self.pgm, "pvw": self.pvw, "has_dve": self.top["dve"] > 0,
            "inputs": [{"id": i, "long": v["long"], "short": v["short"], "external": v["port"] == 0,
                        "me": bool(v["me"] & 1), "aux": bool(v["avail"] & 1), "key": bool(v["avail"] & 16)}
                       for i, v in inputs],
            "trans": dict(self.trans), "ftb": dict(self.ftb),
            "usk": rows(self.usk, self.usk_count), "dsk": rows(self.dsk, self.top["dsk"]),
            "aux": [{"n": i, "source": s} for i, s in sorted(self.aux.copy().items()) if i < self.top["aux"]],
        }

    # ---------------- 명령 ----------------
    def execute(self, key: str, value=None, n: int = 0):
        """화면의 항목 하나를 바꾼다. 잘못된 값은 ValueError"""
        name, payload = self.build(key, value, int(n or 0))
        self._send(name, payload)

    def build(self, key, value, n):
        def num(lo, hi, scale=1):
            v = float(value)
            if not lo <= v <= hi:
                raise ValueError(f"Value must be between {lo} and {hi}.")
            return int(round(v * scale))

        def src(flag=None):
            v = int(value)
            info = self.inputs.get(v)
            if info is None or (flag == "me" and not info["me"] & 1) or (flag == "aux" and not info["avail"] & 1):
                raise ValueError("This switcher has no such input.")
            return v

        rate = lambda: num(1, 250)
        flag = lambda: 1 if value else 0

        # 전환
        if key == "pvw": return "CPvI", struct.pack(">BxH", 0, src("me"))
        if key == "cut": return "DCut", bytes(4)
        if key == "auto": return "DAut", bytes(4)
        if key == "style":
            if int(value) == 3 and not self.top["dve"]:
                raise ValueError("This switcher has no DVE transition.")
            return "CTTp", bytes([1, 0, num(0, 3), 0])
        if key == "next":
            allowed = (1 << (1 + self.usk_count)) - 1
            v = int(value)
            if not v or v & ~allowed:
                raise ValueError("Pick at least one layer for the transition.")
            return "CTTp", bytes([2, 0, 0, v])
        if key == "mix_rate": return "CTMx", bytes([0, rate(), 0, 0])
        if key == "dip_rate": return "CTDp", struct.pack(">BBBxHxx", 1, 0, rate(), 0)
        if key == "dip_input": return "CTDp", struct.pack(">BBBxHxx", 2, 0, 0, src("me"))
        if key.startswith("wipe_"):
            p = bytearray(20)
            bit, off, fmt, val = {
                "wipe_rate": (0, 3, ">B", rate), "wipe_pattern": (1, 4, ">B", lambda: num(0, 17)),
                "wipe_width": (2, 6, ">H", lambda: num(0, 50, 100)),
                "wipe_softness": (5, 12, ">H", lambda: num(0, 100, 100)), "wipe_reverse": (8, 18, ">B", flag),
            }[key]
            struct.pack_into(">H", p, 0, 1 << bit)
            struct.pack_into(fmt, p, off, val())
            return "CTWp", bytes(p)
        if key == "dve_rate":
            return "CTDv", struct.pack(">HBB", 1, 0, rate()) + bytes(16)
        if key == "ftb": return "FtbA", bytes(4)
        if key == "ftb_rate": return "FtbC", bytes([1, 0, rate(), 0])

        # 업스트림 키어
        if key.startswith("usk_"):
            if n not in self.usk or n >= self.usk_count:
                raise ValueError("No such keyer.")
            k = key[4:]
            if k == "onair": return "CKOn", bytes([0, n, flag(), 0])
            if k == "type":
                if int(value) == 3 and not self.top["dve"]:
                    raise ValueError("This switcher has no DVE.")
                return "CKTp", bytes([1, 0, n, num(0, 3), 0, 0, 0, 0])
            if k == "fill": return "CKeF", struct.pack(">BBH", 0, n, src("me"))
            if k == "key": return "CKeC", struct.pack(">BBH", 0, n, src())
            if k in ("premult", "clip", "gain", "invert"):
                return "CKLm", self._luma(k, n, num, flag, 1)
            if k == "pip":  # 크기와 위치를 한 번에. 화면은 가로 -16~16, 세로 -9~9
                size, x, y = (float(value[i]) for i in ("size", "x", "y"))
                if not (0.05 <= size <= 1 and -32 <= x <= 32 and -18 <= y <= 18):
                    raise ValueError("PIP size or position is out of range.")
                s, x, y = (int(round(v * 1000)) for v in (size, x, y))
                return "CKDV", struct.pack(">IBBxxIIii", 0b1111, 0, n, s, s, x, y) + bytes(40)
            if k == "border":
                return "CKDV", struct.pack(">IBB", 1 << 5, 0, n) + bytes(22) + bytes([flag()]) + bytes(35)

        # 다운스트림 키어
        if key.startswith("dsk_"):
            if n not in self.dsk or n >= self.top["dsk"]:
                raise ValueError("No such keyer.")
            k = key[4:]
            if k == "onair": return "CDsL", bytes([n, flag(), 0, 0])
            if k == "auto": return "DDsA", bytes([0, n, 0, 0]) if self.version >= V8_0_1 else bytes([n, 0, 0, 0])
            if k == "tie": return "CDsT", bytes([n, flag(), 0, 0])
            if k == "rate": return "CDsR", bytes([n, rate(), 0, 0])
            if k == "fill": return "CDsF", struct.pack(">BxH", n, src("me"))
            if k == "key": return "CDsC", struct.pack(">BxH", n, src())
            if k in ("premult", "clip", "gain", "invert"):
                return "CDsG", self._luma(k, n, num, flag, 0)

        if key == "aux":
            if n not in self.aux or n >= self.top["aux"]:
                raise ValueError("No such AUX output.")
            return "CAuS", struct.pack(">BBH", 1, n, src("aux"))
        if key in ("name_long", "name_short"):
            if n not in self.inputs:
                raise ValueError("This switcher has no such input.")
            text = str(value or "").strip()
            if not text:
                raise ValueError("Enter a name.")
            long = key == "name_long"
            return "CInL", (struct.pack(">BxH", 1 if long else 2, n)
                            + (fit_utf8(text, 20) if long else bytes(20))
                            + (bytes(4) if long else fit_utf8(text, 4)) + bytes(4))
        raise ValueError("Unknown setting.")

    @staticmethod
    def _luma(k, n, num, flag, me_bytes):
        """CKLm(M/E 바이트 있음) 과 CDsG(없음) 는 앞부분만 한 바이트 다르다"""
        bit = {"premult": 0, "clip": 1, "gain": 2, "invert": 3}[k]
        p = bytearray(12)
        p[0] = 1 << bit
        p[1 + me_bytes] = n
        if k == "premult":
            p[2 + me_bytes] = flag()
        elif k == "invert":
            p[8] = flag()
        else:
            struct.pack_into(">H", p, 4 if k == "clip" else 6, num(0, 100, 10))
        return bytes(p)
