"""
Behringer WING (WING / WING Compact / WING Rack) — OSC over UDP 2223.

J 님이 실기로 검증한 동작(라이브러리 NEXT/PREV/GO 탐색, /$ctl/lib/$active 조회,
페이더 dB 전송, 뮤트 int 전송)은 명령 형식을 그대로 유지했다.
바뀐 것:
  - time.sleep -> asyncio.sleep (이벤트 루프를 막지 않음)
  - 수신을 콜백 하나로 통합 (recvfrom 경합 제거)
  - 스냅샷 이름 하드코딩 제거 -> hub_config.json 의 console_options.snapshot_names
  - 연속 리콜 명령이 겹치지 않도록 asyncio.Lock 으로 직렬화
  - 피드백: 2초마다 현재 스냅샷 폴링 (기존과 같은 방식). 옵션 subscribe=true 면
    /*s 구독으로 페이더/뮤트 변경도 받는다 (미검증, 아래 주의 참고).
"""
import asyncio
import re
from typing import Optional

from . import osc
from .base import UDPConsoleDriver, make_banks, parse_target
from .faderlaw import db_to_norm, norm_to_db
from .oscparams import OSCParamMixin
from .strip import Bool, Codec, Color, FaderDB, Text

_N, _T = Codec(), Text()


# 문서 부록 "WING Colors" 1~12: gray blue, medium blue, dark blue, turquoise, green, olive green,
# yellow, orange, red, coral, pink, mauve
WING_COLORS = ["gray", "blue", "blue", "cyan", "green", "green", "yellow", "orange", "red", "red", "pink", "purple"]


def _wing_param_map():
    m = {
        "name": ("name", _T, "s"), "color": ("col", Color(WING_COLORS, first=1), "i"),
        "trim": ("in/set/trim", _N, "f"), "invert": ("in/set/inv", Bool(), "i"),
        "hpf_on": ("flt/lc", Bool(), "i"), "hpf_freq": ("flt/lcf", _N, "f"),
        "eq_on": ("eq/on", Bool(), "i"),
        "gate_on": ("gate/on", Bool(), "i"), "gate_thr": ("gate/thr", _N, "f"), "gate_range": ("gate/range", _N, "f"),
        "dyn_on": ("dyn/on", Bool(), "i"), "dyn_thr": ("dyn/thr", _N, "f"), "dyn_ratio": ("dyn/ratio", _N, "f"),
        "dyn_attack": ("dyn/att", _N, "f"), "dyn_release": ("dyn/rel", _N, "f"), "dyn_gain": ("dyn/gain", _N, "f"),
        "pan": ("pan", _N, "f"),
        "fader": ("fdr", FaderDB(), "f"), "mute": ("mute", Bool(), "i"),
    }
    for b in range(1, 5):
        m[f"eq{b}_freq"] = (f"eq/{b}f", _N, "f")
        m[f"eq{b}_gain"] = (f"eq/{b}g", _N, "f")
        m[f"eq{b}_q"] = (f"eq/{b}q", _N, "f")
    return m

LIB = "/$ctl/lib"


class WingDriver(OSCParamMixin, UDPConsoleDriver):
    DEFAULT_PORT = 2223
    MODEL_NAME = "Behringer WING"
    CAPABILITIES = frozenset({"fader", "mute", "recall", "recall_next_prev", "show_list", "feedback_scene", "strip"})
    # WING 은 실제 단위(dB/Hz/ms)로 주고받는다. 입력 게인/팬텀은 채널이 아니라 소스(io/in) 쪽이라 트림만 노출.
    PARAM_MAP = _wing_param_map()
    SEND_MAP = {"level": ("send/{b}/lvl", FaderDB(), "f"), "on": ("send/{b}/on", Bool(), "i")}
    PARAM_OVERRIDES = {"hpf_freq": {"max": 2000}, "dyn_release": {"max": 3000}}
    STRIP_LIMITS = {"ch": 40, "aux": 8, "bus": 16, "mtx": 8, "main": 4, "dca": 16}
    VERIFIED = True  # 명령 형식은 J 님이 실기 검증. 새 비동기 구조 자체는 실기 미검증.
    KEEPALIVE_INTERVAL = 2.0

    PATHS = {"ch": "/ch/{n}", "aux": "/aux/{n}", "bus": "/bus/{n}", "mtx": "/mtx/{n}",
             "dca": "/dca/{n}", "main": "/main/{n}"}

    def __init__(self, target_ip="192.168.219.106", port=None, name=None, options=None):
        super().__init__(target_ip, port, name, options)
        self.show_list = []
        self._recall_lock = asyncio.Lock()
        self.step_delay = float(self.options.get("step_delay", 0.08))
        # WING 은 구독(/*s)이 '마지막 요청자 하나'에게만 간다는 문서 설명이 있어,
        # WING Edit 등 다른 앱과 충돌할 수 있으므로 기본은 꺼 둔다.
        self.subscribe = bool(self.options.get("subscribe", False))

    def banks(self):
        return make_banks(40, [("aux", "AUX", 8), ("bus", "BUS", 16), ("dca", "DCA", 16), ("main", "MAIN L/R", 1)])

    def snapshot_list(self):
        lst = super().snapshot_list()
        if lst:
            return lst
        # 이름을 모르면 번호만 (WING 은 NEXT/PREV 상대 이동이라 번호 = 리스트 순서)
        return [{"id": i, "name": f"Snapshot {i}"} for i in range(1, int(self.options.get("snapshot_count", 20)) + 1)]

    # --------------------------------------------------------------- I/O
    def _send(self, addr, args=()):
        self.send(osc.encode(addr, args))

    async def on_connected_once(self):
        self._send("/?")
        for q in ("/$ctl/lib/$shows", "/$ctl/lib/$actshow", "/$ctl/lib/$active"):
            self._send(q)
        await asyncio.sleep(0.5)  # 응답은 on_datagram 이 비동기로 받는다
        await self.load_metadata()

    def keepalive(self):
        self._send(f"{LIB}/$active")
        if self.subscribe:
            self._send("/*s")

    def on_datagram(self, data: bytes):
        for addr, vals in osc.decode_packet(data):
            self._handle_osc(addr, vals)

    # ---------------------------------------------------- 채널 상세
    def strip_prefix(self, target):
        kind, n = parse_target(target)
        if kind in self.STRIP_LIMITS and 1 <= n <= self.STRIP_LIMITS[kind]:
            return f"/{kind}/{n}"
        return None

    def send_buses(self, target):
        return 16 if target.startswith(("ch/", "aux/")) else 0

    def param_applies(self, target, key):
        if target.startswith("dca/"):
            return key in ("name", "color", "fader", "mute")
        return super().param_applies(target, key)

    def pick_wire_value(self, vals):
        # 조회 응답은 ,sff / ,sfi (표시 문자열, 0~1, 실제값) -> 실제값. 이름은 ,s
        return vals[2] if len(vals) >= 3 else vals[-1]

    def _handle_osc(self, addr, vals):
        if not vals:
            return
        self.try_param_reply(addr, vals)
        if addr == f"{LIB}/$shows":
            self.show_list = [v for v in vals if isinstance(v, str) and v]
        elif addr == f"{LIB}/$actshow":
            self.show_name = str(vals[0])
        elif addr == f"{LIB}/$active":
            name = str(vals[0]).replace("I:/", "").replace(".snap", "").strip()
            if name and name != self.current_name:
                self.current_name = name
                for s in self.snapshot_list():
                    if s["name"] == name or s["name"] in name:
                        self.current_idx = s["id"]
                        break
                self.emit_scene()
        else:
            # 구독/조회 응답: /ch/1/fdr -> ,sff (문자열, 정규화값, dB) 또는 ,f (dB)
            m = re.match(r"^/(ch|aux|bus|mtx|dca|main)/(\d+)/(fdr|mute)$", addr)
            if not m:
                return
            target = f"{m.group(1)}/{m.group(2)}"
            if m.group(3) == "fdr":
                floats = [v for v in vals if isinstance(v, float)]
                if len(floats) >= 2:
                    self.emit_fader(target, db_to_norm(floats[1]))
                elif floats:
                    self.emit_fader(target, db_to_norm(floats[0]))
            else:
                ints = [v for v in vals if isinstance(v, int)]
                if ints:
                    self.emit_mute(target, ints[-1] == 1)

    # ---------------------------------------------------------- 제어
    def _addr(self, target, leaf):
        kind, n = parse_target(target)
        tpl = self.PATHS.get(kind)
        if not tpl:
            self.unsupported(leaf, target)
            return None
        return tpl.format(n=n) + "/" + leaf

    def handle_fader(self, target: str, val: float):
        addr = self._addr(target, "fdr")
        if addr:
            db = norm_to_db(val)
            self._send(addr, [float(max(db, -144.0))])

    def handle_mute(self, target: str, val: int):
        addr = self._addr(target, "mute")
        if addr:
            self._send(addr, [1 if int(val) == 1 else 0])

    def handle_recall(self, action: str, num: Optional[int] = None, target: Optional[str] = None):
        self.spawn(self._recall(action, num, target))

    async def _recall(self, action, num, target):
        async with self._recall_lock:
            act = lambda a: self._send(f"{LIB}/$action", [a])
            count = len(self.snapshot_list())
            if action == "next":
                act("NEXT"); await asyncio.sleep(0.12); act("GO")
                if self.current_idx and self.current_idx < count:
                    self.current_idx += 1
            elif action == "prev":
                act("PREV"); await asyncio.sleep(0.12); act("GO")
                if self.current_idx and self.current_idx > 1:
                    self.current_idx -= 1
            elif action in ("load", "direct") and num is not None:
                target_idx = int(num)
                cur = self.current_idx or 1
                steps = target_idx - cur
                for _ in range(abs(steps)):
                    act("NEXT" if steps > 0 else "PREV")
                    await asyncio.sleep(self.step_delay)
                await asyncio.sleep(0.05)
                act("GO")
                self.current_idx = target_idx
            elif action == "load_show":
                val = target if isinstance(target, str) else int(num)
                self._send(f"{LIB}/$actionshow", [val])
                return
            else:
                return
            await asyncio.sleep(0.2)
            self._send(f"{LIB}/$active")  # 실제 활성 스냅샷으로 위치 보정
            self.emit_scene()
