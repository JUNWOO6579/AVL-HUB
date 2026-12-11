"""
Behringer X32 / Midas M32 (UDP 10023) 와 X Air XR12/16/18, Midas MR12/18 (UDP 10024).

두 계열은 같은 OSC 문법을 쓰고 경로만 조금 다르다.
  - /xremote 를 10초 안에 다시 보내야 변경 알림을 계속 받는다 (5초마다 전송).
  - 믹서는 '보낸 포트'로 답장한다. 예전 드라이버는 SimpleUDPClient(임의 포트)로 보내고
    10023 에서 듣고 있어서 피드백/씬 이름이 들어오지 않았다. 이제 같은 소켓으로 송수신.
  - 페이더 값은 0.0~1.0 (믹서 자체 페이더 법칙) 이라 UI 값을 그대로 보낸다.
  - 뮤트는 'on' 파라미터 (1=소리남, 0=뮤트) 라 반대로 보낸다.
"""
import re
from typing import Optional

from . import osc
from .base import UDPConsoleDriver, make_banks, parse_target


class X32Driver(UDPConsoleDriver):
    DEFAULT_PORT = 10023
    MODEL_NAME = "Behringer X32 / Midas M32"
    CAPABILITIES = frozenset({"fader", "mute", "recall", "feedback", "scene_names"})
    KEEPALIVE_INTERVAL = 5.0
    SCENE_COUNT = 100  # X32 씬 000~099

    def __init__(self, target_ip="192.168.219.107", port=None, name=None, options=None):
        super().__init__(target_ip, port, name, options)

    # 대상 -> OSC 경로 (페이더, 온) ---------------------------------------
    def path(self, target):
        kind, n = parse_target(target)
        if kind == "ch":
            return f"/ch/{n:02d}/mix"
        if kind in ("aux", "auxin"):
            return f"/auxin/{n:02d}/mix"
        if kind in ("bus", "mix"):
            return f"/bus/{n:02d}/mix"
        if kind == "mtx":
            return f"/mtx/{n:02d}/mix"
        if kind == "main":
            return "/main/st/mix" if n == 1 else "/main/m/mix"
        if kind == "dca":
            return f"/dca/{n}"
        return None

    def banks(self):
        return make_banks(32, [("aux", "AUX IN", 8), ("bus", "BUS", 16), ("dca", "DCA", 8), ("main", "MAIN L/R", 1)])

    # --------------------------------------------------------------- I/O
    def _send(self, addr, args=()):
        self.send(osc.encode(addr, args))

    def keepalive(self):
        self._send("/xremote")

    async def on_connected_once(self):
        self.keepalive()
        await self.load_metadata()  # 우선 빈 목록으로 UI 를 띄우고
        self.request_names()        # 이름이 들어오는 대로 갱신

    def request_names(self):
        self._send("/-show/name")
        for i in range(self.SCENE_COUNT):
            self._send(f"/-show/showfile/scene/{i:03d}/name")

    def on_datagram(self, data):
        changed = False
        for addr, vals in osc.decode_packet(data):
            changed |= self.on_osc(addr, vals)
        if changed:
            self.schedule_metadata()

    def _target_from_path(self, addr):
        m = re.match(r"^/(ch|auxin|bus|mtx)/(\d+)/mix/(fader|on)$", addr)
        if m:
            kind = {"auxin": "aux"}.get(m.group(1), m.group(1))
            return f"{kind}/{int(m.group(2))}", m.group(3)
        m = re.match(r"^/dca/(\d+)/(fader|on)$", addr)
        if m:
            return f"dca/{int(m.group(1))}", m.group(2)
        m = re.match(r"^/(main/st|lr)/mix/(fader|on)$", addr)
        if m:
            return "main/1", m.group(2)
        return None, None

    def on_osc(self, addr, vals) -> bool:
        """True 를 돌려주면 메타데이터를 다시 브로드캐스트."""
        if not vals:
            return False
        target, leaf = self._target_from_path(addr)
        if target:
            if leaf == "fader":
                self.emit_fader(target, float(vals[0]))
            else:
                self.emit_mute(target, int(vals[0]) == 0)
            return False
        if addr == "/-show/name":
            self.show_name = str(vals[0]) or self.show_name
            return True
        m = re.match(r"^/-show/showfile/scene/(\d+)/name$", addr)
        if m:
            name = str(vals[0]).strip()
            if name:
                self.snapshots[int(m.group(1)) + 1] = name  # UI 는 1부터
                return True
        return False

    # ---------------------------------------------------------- 제어
    def handle_fader(self, target, val):
        p = self.path(target)
        if not p:
            return self.unsupported("fader", target)
        self._send(f"{p}/fader", [max(0.0, min(1.0, float(val)))])

    def handle_mute(self, target, val):
        p = self.path(target)
        if not p:
            return self.unsupported("mute", target)
        self._send(f"{p}/on", [0 if int(val) == 1 else 1])

    def handle_recall(self, action, num=None, target=None):
        idx = self._resolve_idx(action, num)
        if idx is None:
            return
        self._send("/-action/goscene", [idx - 1])  # X32 씬 번호는 0부터
        self.current_idx = idx
        self.current_name = self.snapshots.get(idx, "")
        self.emit_scene()

    def _resolve_idx(self, action, num) -> Optional[int]:
        if action in ("next", "prev"):
            cur = self.current_idx or 1
            return max(1, cur + (1 if action == "next" else -1))
        return int(num) if num is not None else None


class XAirDriver(X32Driver):
    DEFAULT_PORT = 10024
    MODEL_NAME = "Behringer X Air / Midas MR"
    SCENE_COUNT = 64  # 스냅샷 01~64

    def path(self, target):
        kind, n = parse_target(target)
        if kind == "ch":
            return f"/ch/{n:02d}/mix"
        if kind in ("bus", "aux", "mix"):
            return f"/bus/{n}/mix"
        if kind == "main":
            return "/lr/mix"
        if kind == "dca":
            return f"/dca/{n}"
        return None

    def banks(self):
        return make_banks(16, [("bus", "BUS", 6), ("dca", "DCA", 4), ("main", "MAIN L/R", 1)])

    def _target_from_path(self, addr):
        m = re.match(r"^/bus/(\d+)/mix/(fader|on)$", addr)
        if m:
            return f"bus/{int(m.group(1))}", m.group(2)
        return super()._target_from_path(addr)

    def request_names(self):
        for i in range(1, self.SCENE_COUNT + 1):
            self._send(f"/-snap/{i:02d}/name")

    def on_osc(self, addr, vals):
        m = re.match(r"^/-snap/(\d+)/name$", addr)
        if m and vals:
            name = str(vals[0]).strip()
            if name:
                self.snapshots[int(m.group(1))] = name
                return True
            return False
        return super().on_osc(addr, vals)

    def handle_recall(self, action, num=None, target=None):
        idx = self._resolve_idx(action, num)
        if idx is None:
            return
        self._send("/-snap/load", [idx])  # X Air 스냅샷은 1부터
        self.current_idx = idx
        self.current_name = self.snapshots.get(idx, "")
        self.emit_scene()


# 이전 이름 호환
XR18Driver = XAirDriver
