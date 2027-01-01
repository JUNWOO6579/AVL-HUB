"""
범용 드라이버 두 개.

1) GenericOSCDriver — 주소 템플릿을 설정으로 받는 OSC 드라이버.
   전용 드라이버가 없는 OSC 지원 장비(DiGiCo Generic OSC, Yamaha OSC 모드, RCF M-18,
   TouchOSC 브리지, QLab 등)를 코드 수정 없이 붙이기 위한 탈출구.

   hub_config.json 예:
   "console_options": {
     "fader": "/ch/{n}/fader", "fader_type": "norm",      # norm(0~1) | db | db100(int)
     "mute":  "/ch/{n}/mute",  "mute_on": 1, "mute_off": 0,
     "recall": "/scene/recall", "recall_offset": 0,
     "paths": {"main": "/main", "dca": "/dca/{n}"},       # 대상 종류별 접두어(선택)
     "keepalive": "/xremote", "keepalive_interval": 5
   }

2) UnsupportedConsole — 아직 드라이버가 없는 기종. 예전처럼 WING 드라이버로
   '대체'하면 엉뚱한 장비에 WING 패킷을 보내게 되므로, 아무것도 보내지 않고 UI 에 알린다.
"""
from .base import BaseConsoleDriver, UDPConsoleDriver, make_banks, parse_target
from . import osc
from .faderlaw import norm_to_db


class GenericOSCDriver(UDPConsoleDriver):
    DEFAULT_PORT = 8000
    MODEL_NAME = "Generic OSC"
    CAPABILITIES = frozenset({"fader", "mute", "recall"})

    def __init__(self, target_ip="127.0.0.1", port=None, name=None, options=None):
        super().__init__(target_ip, port, name, options)
        self.KEEPALIVE_INTERVAL = float(self.options.get("keepalive_interval", 5))

    def banks(self):
        return make_banks(int(self.options.get("inputs", 32)),
                          [("dca", "DCA", int(self.options.get("dcas", 8))), ("main", "MAIN", 1)])

    def keepalive(self):
        if self.options.get("keepalive"):
            self.send(osc.encode(self.options["keepalive"]))

    def _addr(self, target, key):
        tpl = self.options.get(key)
        if not tpl:
            return None
        kind, n = parse_target(target)
        paths = self.options.get("paths", {})
        if kind != "ch":
            if kind not in paths:
                return None
            # 템플릿의 '/ch/{n}' 부분을 대상 종류 접두어로 바꾼다
            tpl = tpl.replace("/ch/{n}", paths[kind])
        return tpl.format(n=n, n0=n - 1, n2=f"{n:02d}")

    def handle_fader(self, target, val):
        addr = self._addr(target, "fader")
        if not addr:
            return self.unsupported("fader", target)
        t = self.options.get("fader_type", "norm")
        if t == "db":
            arg = float(max(norm_to_db(val), -144.0))
        elif t == "db100":
            db = norm_to_db(val)
            arg = -32768 if db <= -90 else int(db * 100)
        else:
            arg = float(max(0.0, min(1.0, val)))
        self.send(osc.encode(addr, [arg]))

    def handle_mute(self, target, val):
        addr = self._addr(target, "mute")
        if not addr:
            return self.unsupported("mute", target)
        v = self.options.get("mute_on", 1) if int(val) == 1 else self.options.get("mute_off", 0)
        self.send(osc.encode(addr, [v]))

    def handle_recall(self, action, num=None, target=None):
        addr = self.options.get("recall")
        if not addr or num is None:
            return
        self.send(osc.encode(addr, [int(num) + int(self.options.get("recall_offset", 0))]))
        self.current_idx = int(num)
        self.emit_scene()


class UnsupportedConsole(BaseConsoleDriver):
    MODEL_NAME = "미지원 콘솔"
    CAPABILITIES = frozenset()

    def __init__(self, target_ip, port=None, name=None, options=None, reason=""):
        super().__init__(target_ip, port, name, options)
        self.reason = reason

    async def open_transport(self):
        self.emit_log(f"아직 드라이버가 없습니다. {self.reason}")

    def close_transport(self):
        pass

    def banks(self):
        return []

    def handle_recall(self, action, num=None, target=None):
        self.unsupported("recall")

    def handle_fader(self, target, val):
        self.unsupported("fader", target)

    def handle_mute(self, target, val):
        self.unsupported("mute", target)


class NotConfiguredConsole(UnsupportedConsole):
    """IP 를 아직 넣지 않은 콘솔. 아무것도 보내지 않고 안내만 남긴다."""
    MODEL_NAME = "IP 미설정"

    async def open_transport(self):
        self.emit_log(self.reason)
