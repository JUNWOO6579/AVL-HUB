"""
Yamaha 디지털 믹서 공용 드라이버 — RCP (Remote Control Protocol), TCP 49280, 줄 단위 텍스트.

대상: DM3, DM7, TF, CL, QL, RIVAGE PM (같은 문법, 채널 수·씬 명령만 다름)
  set MIXER:Current/InCh/Fader/Level <ch0> 0 <dB*100>     (-32768 = -inf)
  set MIXER:Current/InCh/Fader/On    <ch0> 0 <1|0>         (1 = 소리남)
  ssrecall_ex <scene_a|MIXER:Lib/Scene> <번호>
믹서는 다른 곳(콘솔 표면, 다른 앱)에서 바뀐 값을 NOTIFY 줄로 보내 준다 -> UI 피드백.

주의(미검증): 모델별 씬 명령, 스테레오 버스 경로('St'), 채널 수는 공개 자료와
Companion yamaha-rcp 모듈 기준이다. 실기에서 OK/ERROR 응답을 보고 프로파일을 고치면 된다.
"""
import re
import shlex
from typing import Optional

from .base import TCPConsoleDriver, make_banks, parse_target
from .faderlaw import db_to_norm, norm_to_db
from .strip import Bool, Codec, Text


class _FaderX100(Codec):
    """UI 페이더 위치 <-> dB*100 정수 (-32768 = -inf)."""
    def to_wire(self, v):
        db = norm_to_db(v)
        return -32768 if db <= -90 else int(round(max(-138.0, min(10.0, db)) * 100))

    def from_wire(self, v):
        v = int(v)
        return 0.0 if v <= -13800 else round(db_to_norm(v / 100.0), 4)


class _Pan63(Codec):
    """UI -100~100 <-> Yamaha -63~63."""
    def to_wire(self, v):
        return int(round(max(-100.0, min(100.0, float(v))) * 63 / 100))

    def from_wire(self, v):
        return round(int(v) * 100 / 63)


# 공통키 -> (RCP 주소, Codec). x = 채널(0부터), y = 0 (센드는 y = 버스-1)
# 미검증: CL/QL/TF/DM 공통으로 알려진 주소만 넣었다. 콘솔이 모르는 주소면 응답이 없고
# UI 에서 그 컨트롤은 숨겨진다. EQ 주파수/게인, 다이내믹스 수치는 단위 확인 후 추가 예정.
RCP_INCH = {
    "name": ("MIXER:Current/InCh/Label/Name", Text()),
    "hpf_on": ("MIXER:Current/InCh/HPF/On", Bool()),
    "eq_on": ("MIXER:Current/InCh/PEQ/On", Bool()),
    "gate_on": ("MIXER:Current/InCh/Dyna1/On", Bool()),
    "dyn_on": ("MIXER:Current/InCh/Dyna2/On", Bool()),
    "pan": ("MIXER:Current/InCh/ToSt/Pan", _Pan63()),
    "fader": ("MIXER:Current/InCh/Fader/Level", _FaderX100()),
    "mute": ("MIXER:Current/InCh/Fader/On", Bool(invert=True)),
}
RCP_SEND = {"level": ("MIXER:Current/InCh/ToMix/Level", _FaderX100()),
            "on": ("MIXER:Current/InCh/ToMix/On", Bool())}

PROFILES = {
    #        입력,  Mix, Mtx, DCA, 씬 명령 대상,            씬 번호 범위
    "DM3":    dict(inputs=16, mix=6, mtx=2, dca=8, scene="scene_a", scene_b="scene_b", scenes=100),
    "DM7":    dict(inputs=72, mix=48, mtx=12, dca=24, scene="scene_a", scene_b="scene_b", scenes=500),
    "TF":     dict(inputs=48, mix=20, mtx=4, dca=8, scene="scene_a", scene_b="scene_b", scenes=100),
    "CL_QL":  dict(inputs=72, mix=24, mtx=8, dca=16, scene="MIXER:Lib/Scene", scene_b=None, scenes=300),
    "Rivage": dict(inputs=144, mix=72, mtx=36, dca=24, scene="MIXER:Lib/Scene", scene_b=None, scenes=1000),
}

KIND_TO_RCP = {"ch": "InCh", "mix": "Mix", "aux": "Mix", "bus": "Mix", "mtx": "Mtx", "dca": "DCA", "main": "St"}
RCP_TO_KIND = {"InCh": "ch", "Mix": "mix", "Mtx": "mtx", "DCA": "dca", "St": "main"}


class YamahaRCPDriver(TCPConsoleDriver):
    DEFAULT_PORT = 49280
    MODEL_NAME = "Yamaha"
    CAPABILITIES = frozenset({"fader", "mute", "recall", "feedback", "strip"})
    KEEPALIVE_INTERVAL = 10.0
    PROFILE = "DM3"

    def __init__(self, target_ip="192.168.219.109", port=None, name=None, options=None):
        super().__init__(target_ip, port, name or self.MODEL_NAME, options)
        self.p = dict(PROFILES[self.PROFILE])
        self.p.update({k: v for k, v in self.options.items() if k in self.p})  # 옵션으로 덮어쓰기 가능
        self.stereo_path = self.options.get("stereo_path", "St")

    def banks(self):
        p = self.p
        return make_banks(min(p["inputs"], 48), [("mix", "MIX", min(p["mix"], 16)), ("dca", "DCA", min(p["dca"], 8)),
                                                ("main", "STEREO", 1)])

    def snapshot_list(self):
        lst = super().snapshot_list()
        if lst:
            return lst
        out = [{"id": i, "name": f"Scene {i:03d}"} for i in range(1, self.p["scenes"])]
        if self.p.get("scene_b"):
            # A/B 두 뱅크: id 1~99 = A, 1001~1099 = B
            out += [{"id": 1000 + i, "name": f"Scene B{i:02d}"} for i in range(1, self.p["scenes"])]
        return out

    # ----------------------------------------------------------- 송신
    def cmd(self, line: str):
        self.send((line.strip() + "\n").encode("utf-8"))

    def keepalive(self):
        self.cmd("devstatus runmode")

    async def on_tcp_connected(self):
        self.cmd("devinfo productname")
        self.cmd(f"sscurrent_ex {self.p['scene']}")

    def _path(self, target, leaf):
        kind, n = parse_target(target)
        rcp = KIND_TO_RCP.get(kind)
        if not rcp:
            return None
        if rcp == "St":
            return f"MIXER:Current/{self.stereo_path}/Fader/{leaf} 0 0"
        return f"MIXER:Current/{rcp}/Fader/{leaf} {n - 1} 0"

    def handle_fader(self, target, val):
        path = self._path(target, "Level")
        if not path:
            return self.unsupported("fader", target)
        db = norm_to_db(val)
        raw = -32768 if db <= -90 else int(round(max(-138.0, min(10.0, db)) * 100))
        self.cmd(f"set {path} {raw}")

    def handle_mute(self, target, val):
        path = self._path(target, "On")
        if not path:
            return self.unsupported("mute", target)
        self.cmd(f"set {path} {0 if int(val) == 1 else 1}")

    def handle_recall(self, action, num=None, target=None):
        if action in ("next", "prev"):
            cur = self.current_idx or 1
            num = max(1, cur + (1 if action == "next" else -1))
        if num is None:
            return
        idx = int(num)
        bank = self.p["scene"]
        scene_no = idx
        if idx > 1000 and self.p.get("scene_b"):
            bank, scene_no = self.p["scene_b"], idx - 1000
        self.cmd(f"ssrecall_ex {bank} {scene_no}")
        self.current_idx = idx
        self.emit_scene()

    # ----------------------------------------------------------- 수신
    # ---------------------------------------------------- 채널 상세
    def _rcp_index(self):
        if not hasattr(self, "_ridx"):
            self._ridx = {}
        return self._ridx

    def _rcp_spec(self, target, key):
        kind, n = parse_target(target)
        if kind != "ch" or not 1 <= n <= self.p["inputs"]:
            return None
        if key in RCP_INCH:
            addr, codec = RCP_INCH[key]
            x, y = n - 1, 0
        else:
            m = re.match(r"^send(\d+)_(level|on)$", key)
            if not m or int(m.group(1)) > self.p["mix"]:
                return None
            addr, codec = RCP_SEND[m.group(2)]
            x, y = n - 1, int(m.group(1)) - 1
        self._rcp_index()[(addr, x, y)] = (target, key)
        return addr, x, y, codec

    def strip_keys(self, target):
        if not target.startswith("ch/"):
            return super().strip_keys(target)
        keys = list(RCP_INCH)
        for b in range(1, min(self.p["mix"], 16) + 1):
            keys += [f"send{b}_level", f"send{b}_on"]
        return keys

    def request_strip(self, target):
        for key in self.strip_keys(target):
            spec = self._rcp_spec(target, key)
            if spec:
                self.cmd(f"get {spec[0]} {spec[1]} {spec[2]}")

    def request_names(self, targets):
        for t in targets:
            for key in ("name", "fader", "mute"):
                spec = self._rcp_spec(t, key)
                if spec:
                    self.cmd(f"get {spec[0]} {spec[1]} {spec[2]}")

    def set_param(self, target, key, value):
        spec = self._rcp_spec(target, key)
        if not spec:
            return super().set_param(target, key, value)
        addr, x, y, codec = spec
        wire = codec.to_wire(value)
        arg = '"' + str(wire).replace('"', "") + '"' if isinstance(codec, Text) else wire
        self.cmd(f"set {addr} {x} {y} {arg}")
        self.emit_param(target, key, codec.from_wire(wire))

    def _try_param_line(self, tok):
        # OK get <addr> x y value / NOTIFY set <addr> x y value ["표시문자열"]
        if len(tok) < 6 or tok[1] not in ("get", "set"):
            return
        try:
            hit = self._rcp_index().get((tok[2], int(tok[3]), int(tok[4])))
        except ValueError:
            return
        if hit:
            target, key = hit
            codec = self._rcp_spec(target, key)[3]
            try:
                self.emit_param(target, key, codec.from_wire(tok[5]))
            except ValueError:
                pass

    def on_line(self, line: str):
        # 예) NOTIFY set MIXER:Current/InCh/Fader/Level 0 0 -1000 "-10.00"
        #     OK devinfo productname "DM3"
        #     NOTIFY sscurrent_ex scene_a 5
        #     ERROR set InvalidArgument
        try:
            tok = shlex.split(line)
        except ValueError:
            tok = line.split()
        if not tok:
            return
        self._try_param_line(tok)
        if tok[0] == "ERROR":
            print(f"[{self.name}] RCP ERROR: {line}", flush=True)
            return
        if len(tok) >= 4 and tok[1] == "devinfo" and tok[2] == "productname":
            self.show_name = tok[3]
            self.schedule_metadata()
            return
        if len(tok) >= 4 and tok[1] in ("sscurrent_ex", "ssrecall_ex"):
            try:
                n = int(tok[3])
            except ValueError:
                return
            self.current_idx = n + 1000 if tok[2] == self.p.get("scene_b") else n
            self.emit_scene()
            return
        if len(tok) >= 6 and tok[1] == "set" and tok[2].startswith("MIXER:Current/"):
            parts = tok[2].split("/")  # MIXER:Current, InCh, Fader, Level
            if len(parts) < 4:
                return
            kind = RCP_TO_KIND.get(parts[1])
            if not kind:
                return
            target = "main/1" if kind == "main" else f"{kind}/{int(tok[3]) + 1}"
            try:
                value = int(tok[5])
            except ValueError:
                return
            if parts[3] == "Level":
                self.emit_fader(target, 0.0 if value <= -13800 else db_to_norm(value / 100.0))
            elif parts[3] == "On":
                self.emit_mute(target, value == 0)


def _make(profile, title, verified=False):
    return type(f"Yamaha{profile}", (YamahaRCPDriver,),
                {"PROFILE": profile, "MODEL_NAME": title, "VERIFIED": verified})


YamahaDM3 = _make("DM3", "Yamaha DM3")
YamahaDM7 = _make("DM7", "Yamaha DM7")
YamahaTF = _make("TF", "Yamaha TF")
YamahaCLQL = _make("CL_QL", "Yamaha CL / QL")
YamahaRivage = _make("Rivage", "Yamaha RIVAGE PM")
