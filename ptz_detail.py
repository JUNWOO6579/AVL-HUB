"""
PTZ 카메라 세부 설정 (관리자 화면 > 카메라 메뉴 > 세부 설정)

노출, 색, 화질, 포커스 값을 카메라에서 읽어 오고(VISCA 질의) 바꾼다(VISCA 명령).
값은 허브가 아니라 카메라에 저장된다. 바꾼 뒤에는 다시 읽어서 실제로 적용된 값을 돌려준다.

명령은 AVMatrix PTZ1271, PTZOptics, Sony 계열이 함께 쓰는 VISCA 를 기준으로 했다. 기종마다 없는 항목이나
좁은 범위가 있는데, 그때는 카메라가 오류(60 02 / 6x 41)를 돌려주므로 화면에 그대로 알린다.
"""
import socket
import struct
import threading
import time

REPLY_TIMEOUT = 0.4


class Item:
    """set_: 명령 본문(주소/끝 바이트 제외), inq: 질의 본문, kind: 값 형식
    b1 = 1바이트, n1 = 0p, n2 = 0p 0q, n4 = 0p 0q 0r 0s"""

    def __init__(self, group, set_, inq, kind, lo=0, hi=255, choices=None):
        self.group, self.set, self.inq, self.kind = group, bytes.fromhex(set_), bytes.fromhex(inq), kind
        self.lo, self.hi, self.choices = lo, hi, choices

    def encode(self, value) -> bytes:
        v = int(value)
        if self.choices is not None:
            if v not in self.choices:
                raise ValueError("That value can't be selected.")
        elif not self.lo <= v <= self.hi:
            raise ValueError(f"Value must be between {self.lo} and {self.hi}.")
        n = {"n2": 2, "n4": 4}.get(self.kind)
        return self.set + (bytes([v]) if n is None else bytes((v >> 4 * i) & 0x0F for i in reversed(range(n))))

    def decode(self, payload: bytes):
        """응답 본문(y0 50 과 FF 제외) -> 값. 형식이 다르면 None"""
        want = {"n2": 2, "n4": 4}.get(self.kind, 1)
        if len(payload) != want:
            return None
        if want == 1:
            return payload[0]
        if any(b > 0x0F for b in payload):
            return None
        v = 0
        for b in payload:
            v = v << 4 | b
        return v


ON_OFF = (2, 3)  # VISCA: 02 = 켬, 03 = 끔

ITEMS = {
    # 노출
    "ae_mode":    Item("exposure", "010439", "090439", "b1", choices=(0x00, 0x03, 0x0A, 0x0B, 0x0D)),
    "shutter":    Item("exposure", "01044A", "09044A", "n4", 0, 0x15),
    "iris":       Item("exposure", "01044B", "09044B", "n4", 0, 0x11),
    "gain":       Item("exposure", "01044C", "09044C", "n4", 0, 0x0F),
    "bright":     Item("exposure", "01044D", "09044D", "n4", 0, 0x1F),
    "ev_on":      Item("exposure", "01043E", "09043E", "b1", choices=ON_OFF),
    "ev":         Item("exposure", "01044E", "09044E", "n4", 0, 0x0E),
    "gain_limit": Item("exposure", "01042C", "09042C", "n1", 0, 0x0F),
    "backlight":  Item("exposure", "010433", "090433", "b1", choices=ON_OFF),
    "wdr":        Item("exposure", "010451", "090451", "n4", 0, 8),
    "flicker":    Item("exposure", "010423", "090455", "n1", choices=(0, 1, 2)),
    # 색
    "wb_mode":    Item("color", "010435", "090435", "b1",
                       choices=(0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x20)),
    "r_gain":     Item("color", "010443", "090443", "n4", 0, 255),
    "b_gain":     Item("color", "010444", "090444", "n4", 0, 255),
    "color_temp": Item("color", "010420", "090420", "n2", 0, 0x37),
    "saturation": Item("color", "010449", "090449", "n4", 0, 0x0E),
    "hue":        Item("color", "01044F", "09044F", "n4", 0, 0x0E),
    # 화질
    "sharpness":  Item("image", "010442", "090442", "n4", 0, 0x0F),
    "brightness": Item("image", "0104A1", "0904A1", "n4", 0, 0x0E),
    "contrast":   Item("image", "0104A2", "0904A2", "n4", 0, 0x0E),
    "nr2d":       Item("image", "010453", "090453", "n1", 0, 7),
    "nr3d":       Item("image", "010454", "090454", "n1", 0, 8),
    "flip_h":     Item("image", "010461", "090461", "b1", choices=ON_OFF),
    "flip_v":     Item("image", "010466", "090466", "b1", choices=ON_OFF),
    # 포커스
    "af_mode":    Item("focus", "010438", "090438", "b1", choices=ON_OFF),
    "af_zone":    Item("focus", "0104AA", "0904AA", "b1", choices=(0, 1, 2)),
    "af_sens":    Item("focus", "010458", "090458", "b1", choices=(1, 2, 3)),
}

# 값 없이 한 번 실행하는 동작
ACTIONS = {
    "wb_onepush": bytes.fromhex("01041005"),
}

GROUPS = ("exposure", "color", "image", "focus")


# ----------------------------------------------------------------------
# 전송: 명령을 보내고 그 카메라의 응답만 기다린다
# ----------------------------------------------------------------------
class UdpLink:
    def __init__(self, ip, port, proto, next_seq):
        self.addr, self.sony, self.next_seq = (str(ip), int(port)), proto == "sony", next_seq
        self.sock = None
        self.seq = None

    def send(self, body: bytes, inquiry: bool):
        # 늦게 온 이전 응답이 다음 질의의 답으로 읽히지 않도록 질의마다 소켓(보내는 포트)을 새로 연다
        self.close()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        packet = b"\x81" + body + b"\xFF"
        if self.sony:
            self.seq = self.next_seq()
            packet = (b"\x01\x10" if inquiry else b"\x01\x00") + struct.pack(">HI", len(packet), self.seq) + packet
        self.sock.sendto(packet, self.addr)

    def recv(self, timeout: float):
        """VISCA 응답 1개(FF 포함) 또는 None(시간 초과)"""
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            self.sock.settimeout(left)
            try:
                data, addr = self.sock.recvfrom(2048)
            except (socket.timeout, OSError):
                return None
            if addr[0] != self.addr[0]:
                continue
            if self.sony:
                if len(data) < 9 or data[:2] != b"\x01\x11" or struct.unpack(">I", data[4:8])[0] != self.seq:
                    continue
                data = data[8:]
            if len(data) >= 3 and data[0] >= 0x90 and data[-1] == 0xFF:
                return data
        return None

    def close(self):
        if self.sock:
            self.sock.close()
            self.sock = None


class SerialLink:
    """RS422. 같은 선을 조이스틱 명령과 같이 쓰므로 부르는 쪽에서 잠금을 잡는다"""

    def __init__(self, ser, cam_num):
        self.ser, self.cam = ser, int(cam_num)

    def send(self, body: bytes, inquiry: bool):
        self.ser.reset_input_buffer()
        self.ser.write(bytes([0x80 + self.cam]) + body + b"\xFF")

    def recv(self, timeout: float):
        end, buf = time.monotonic() + timeout, b""
        while time.monotonic() < end:
            buf += self.ser.read(1)
            if buf.endswith(b"\xFF"):
                if len(buf) >= 3 and buf[0] == 0x80 + (self.cam << 4):
                    return buf
                buf = b""
        return None

    def close(self):
        pass


def _error_text(code: int) -> str:
    if code == 0x41:
        return "This setting can't be changed in the current mode."
    return "This camera doesn't support that setting or value."


def inquire(link, item: Item):
    """(값, 상태). 상태: ok / unsupported / silent"""
    link.send(item.inq, True)
    end = time.monotonic() + REPLY_TIMEOUT
    while (left := end - time.monotonic()) > 0:
        r = link.recv(left)
        if r is None:
            break
        if r[1] >> 4 == 6:
            return None, "unsupported"
        if r[1] >> 4 == 5 and len(r) > 3:
            value = item.decode(r[2:-1])
            return (value, "ok") if value is not None else (None, "unsupported")
    return None, "silent"


def command(link, body: bytes):
    """(상태, 오류 문구). 상태: ok / error / silent"""
    link.send(body, False)
    end, acked = time.monotonic() + REPLY_TIMEOUT, False
    while (left := end - time.monotonic()) > 0:
        r = link.recv(left)
        if r is None:
            break
        kind = r[1] >> 4
        if kind == 6:
            return "error", _error_text(r[2])
        if kind == 5:
            return "ok", None
        if kind == 4:
            acked = True
    return ("ok" if acked else "silent"), None


class PTZDetail:
    """PTZController 의 연결 설정(IP / RS422)을 그대로 쓴다"""

    def __init__(self, ptz):
        self.ptz = ptz
        self._cam_locks = {}
        self._guard = threading.Lock()

    def _next_seq(self):
        with self._guard:
            cls = type(self.ptz)
            cls._seq = (cls._seq + 1) & 0xFFFFFFFF
            return cls._seq

    def _open(self, cam, cam_table):
        if self.ptz.mode == "RS422":
            if not self.ptz.ser or not self.ptz.ser.is_open:
                self.ptz.init_serial()
            if not self.ptz.ser or not self.ptz.ser.is_open:
                raise ConnectionError("Couldn't open the RS422 port.")
            return SerialLink(self.ptz.ser, cam), self.ptz.io_lock
        info = cam_table.get(str(cam)) or {}
        if not info.get("ip"):
            raise ConnectionError("No camera IP yet. Save the camera connection first.")
        with self._guard:
            lock = self._cam_locks.setdefault(str(cam), threading.Lock())
        return UdpLink(info["ip"], info.get("port", 52381), info.get("proto"), self._next_seq), lock

    def read(self, cam, group, cam_table) -> dict:
        out = {"cam": cam, "group": group, "ok": False, "values": {}, "unsupported": []}
        if group not in GROUPS:
            return {**out, "message": "Unknown setting."}
        link = None
        try:
            link, lock = self._open(cam, cam_table)
            silent = 0
            for key, item in ITEMS.items():
                if item.group != group:
                    continue
                with lock:
                    value, state = inquire(link, item)
                if state == "ok":
                    out["values"][key] = value
                else:
                    out["unsupported"].append(key)
                if state != "silent":
                    out["ok"] = True
                elif not out["ok"]:
                    silent += 1
                    if silent >= 2:  # 처음부터 답이 없으면 나머지를 기다리지 않는다
                        break
        except (ConnectionError, OSError) as e:
            return {**out, "message": str(e)}
        finally:
            if link:
                link.close()
        if not out["ok"]:
            out["unsupported"] = []
            out["message"] = ("The camera didn't report its current values. Check power, IP and port. "
                              "If this model never answers, you can still send changes.")
        return out

    def set(self, cam, key, value, cam_table) -> dict:
        out = {"cam": cam, "key": key, "ok": False, "value": None}
        link = None
        try:
            item = ITEMS.get(key)
            if item:
                body = item.encode(value)
            elif key in ACTIONS:
                body = ACTIONS[key]
            else:
                raise ValueError("Unknown setting.")
            link, lock = self._open(cam, cam_table)
            with lock:
                state, error = command(link, body)
                if item:
                    out["value"], _ = inquire(link, item)
        except (TypeError, ValueError, ConnectionError, OSError) as e:
            return {**out, "message": str(e)}
        finally:
            if link:
                link.close()
        if state == "error":
            return {**out, "message": error}
        if out["value"] is not None and out["value"] != int(value):
            return {**out, "message": "The camera rejected that value. Showing the camera's current value again."}
        out["ok"] = True
        if state == "silent" and out["value"] is None:
            out["message"] = "Sent, but the camera didn't answer, so it couldn't be confirmed."
        return out
