"""
Behringer X32 / Midas M32 (UDP 10023) 와 X Air XR12/16/18, Midas MR12/18 (UDP 10024).

두 계열은 같은 OSC 문법을 쓰고 경로만 조금 다르다.
  - /xremote 를 10초 안에 다시 보내야 변경 알림을 계속 받는다 (5초마다 전송).
  - 믹서는 '보낸 포트'로 답장한다. 예전 드라이버는 SimpleUDPClient(임의 포트)로 보내고
    10023 에서 듣고 있어서 피드백/씬 이름이 들어오지 않았다. 이제 같은 소켓으로 송수신.
  - 페이더 값은 0.0~1.0 (믹서 자체 페이더 법칙) 이라 UI 값을 그대로 보낸다.
  - 뮤트는 'on' 파라미터 (1=소리남, 0=뮤트) 라 반대로 보낸다.
"""
import asyncio
import math
import re
import struct
from typing import Optional

from . import osc
from .base import UDPConsoleDriver, make_banks, parse_target
from .oscparams import OSCParamMixin
from .strip import Bool, Codec, Color, Enum, Lin, Log, Text

_N = Codec()
# 0~7: OFF RD GN YE BL MG CY WH, 8~15: 같은 색의 반전 표시
X32_COLORS = ["", "red", "green", "yellow", "blue", "pink", "cyan", "white"] * 2
X32_RATIOS = [1.1, 1.3, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 7.0, 10.0, 20.0, 100.0]


def _x32_param_map(headamp="/headamp/{n03}"):
    """X32 는 거의 모든 값이 0~1 정규화 float 이라 범위 변환(Codec)이 핵심."""
    m = {
        "name": ("config/name", Text(), "s"), "color": ("config/color", Color(X32_COLORS), "i"),
        "gain": (headamp + "/gain", Lin(-12, 60), "f"), "phantom": (headamp + "/phantom", Bool(), "i"),
        "trim": ("preamp/trim", Lin(-18, 18), "f"), "invert": ("preamp/invert", Bool(), "i"),
        "hpf_on": ("preamp/hpon", Bool(), "i"), "hpf_freq": ("preamp/hpf", Log(20, 400), "f"),
        "eq_on": ("eq/on", Bool(), "i"),
        "gate_on": ("gate/on", Bool(), "i"), "gate_thr": ("gate/thr", Lin(-80, 0), "f"),
        "gate_range": ("gate/range", Lin(3, 60), "f"),
        "dyn_on": ("dyn/on", Bool(), "i"), "dyn_thr": ("dyn/thr", Lin(-60, 0), "f"),
        "dyn_ratio": ("dyn/ratio", Enum(X32_RATIOS), "i"), "dyn_attack": ("dyn/attack", Lin(0, 120), "f"),
        "dyn_release": ("dyn/release", Log(5, 4000), "f"), "dyn_gain": ("dyn/mgain", Lin(0, 24), "f"),
        "pan": ("mix/pan", Lin(-100, 100), "f"),
        "fader": ("mix/fader", _N, "f"), "mute": ("mix/on", Bool(invert=True), "i"),
    }
    for b in range(1, 5):
        m[f"eq{b}_freq"] = (f"eq/{b}/f", Log(20, 20000), "f")
        m[f"eq{b}_gain"] = (f"eq/{b}/g", Lin(-15, 15), "f")
        m[f"eq{b}_q"] = (f"eq/{b}/q", Log(10, 0.3), "f")
    return m


class X32Driver(OSCParamMixin, UDPConsoleDriver):
    DEFAULT_PORT = 10023
    MODEL_NAME = "Behringer X32 / Midas M32"
    CAPABILITIES = frozenset({"fader", "mute", "recall", "feedback", "scene_names", "strip", "meters"})
    PARAM_MAP = _x32_param_map()
    SEND_MAP = {"level": ("mix/{b2}/level", _N, "f"), "on": ("mix/{b2}/on", Bool(), "i")}
    PARAM_OVERRIDES = {"dyn_ratio": {"options": X32_RATIOS}}
    INPUTS = 32
    SEND_BUSES = 16
    METER_PATH = "/meters/1"  # 입력 채널 레벨 (앞 INPUTS 개 값)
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
        loop = asyncio.get_running_loop()
        if getattr(self, "_meters_until", 0) > loop.time():
            self._send("/meters", [self.METER_PATH])  # 콘솔이 약 10초간 50ms 간격으로 보내 준다

    # ---------------------------------------------------- 채널 상세
    def strip_prefix(self, target):
        kind, n = parse_target(target)
        if kind == "ch" and 1 <= n <= self.INPUTS:
            return f"/ch/{n:02d}"
        if kind == "main":
            return "/main/st"
        if kind in ("bus", "mix") and 1 <= n <= 16:
            return f"/bus/{n:02d}"
        return None  # DCA 등은 기본(페이더/뮤트)만

    def send_buses(self, target):
        return self.SEND_BUSES if target.startswith("ch/") else 0

    def param_applies(self, target, key):
        if key in ("gain", "phantom") and not target.startswith("ch/"):
            return False
        return super().param_applies(target, key)

    def request_names(self, targets):
        super().request_names(targets)
        for t in targets:  # DCA / AUX IN 은 상세 파라미터가 없어 이름·페이더·뮤트만 따로 묻는다
            p = self.path(t)
            if p and not self.strip_prefix(t):
                self._send(f"{p}/fader")
                self._send(f"{p}/on")
                self._send(f"{p.removesuffix('/mix')}/config/name")

    def set_meters(self, on: bool):
        loop = asyncio.get_running_loop()
        if on:
            first = getattr(self, "_meters_until", 0) <= loop.time()
            self._meters_until = loop.time() + 12.0  # UI 가 5초마다 갱신 요청, 끊기면 자동 종료
            if first:
                self._send("/meters", [self.METER_PATH])
        else:
            self._meters_until = 0

    def _on_meter_blob(self, blob: bytes):
        loop = asyncio.get_running_loop()
        if loop.time() - getattr(self, "_meter_last", 0) < 0.1:  # UI 로는 최대 10Hz
            return
        self._meter_last = loop.time()
        if len(blob) < 4:
            return
        count = struct.unpack("<i", blob[:4])[0]
        vals = struct.unpack(f"<{min(count, (len(blob) - 4) // 4)}f", blob[4:4 + 4 * min(count, (len(blob) - 4) // 4)])
        out = {}
        for i, v in enumerate(vals[:self.INPUTS]):
            out[f"ch/{i + 1}"] = 20 * math.log10(v) if v > 1e-5 else -90.0
        self.emit_meters(out)

    async def on_connected_once(self):
        self.keepalive()
        await self.load_metadata()  # 우선 빈 목록으로 UI 를 띄우고
        self.request_scene_names()        # 이름이 들어오는 대로 갱신

    def request_scene_names(self):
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
        if addr == self.METER_PATH and isinstance(vals[0], (bytes, bytearray)):
            self._on_meter_blob(bytes(vals[0]))
            return False
        self.try_param_reply(addr, vals)
        target, leaf = self._target_from_path(addr)
        if target:
            if leaf == "fader":
                self.emit_fader(target, float(vals[0]))
            else:
                self.emit_mute(target, int(vals[0]) == 0)
            return False
        m = re.match(r"^/(dca|auxin)/(\d+)/config/name$", addr)
        if m:
            self.emit_param(f"{'aux' if m.group(1) == 'auxin' else 'dca'}/{int(m.group(2))}", "name", str(vals[0]))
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
    PARAM_MAP = _x32_param_map(headamp="/headamp/{n2}")
    INPUTS = 16
    SEND_BUSES = 6
    METER_PATH = "/meters/1"

    def strip_prefix(self, target):
        kind, n = parse_target(target)
        if kind == "ch" and 1 <= n <= self.INPUTS:
            return f"/ch/{n:02d}"
        if kind == "main":
            return "/lr"
        if kind in ("bus", "mix", "aux") and 1 <= n <= 6:
            return f"/bus/{n}"
        return None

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

    def request_scene_names(self):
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
