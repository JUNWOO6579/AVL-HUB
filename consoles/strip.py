"""
채널 스트립 상세 파라미터 공통 모델.

UI 와 드라이버는 '공통 키 + 실제 단위(dB, Hz, ms, %)'로만 이야기한다.
각 드라이버는 PARAM_MAP 에 '공통 키 -> 자기 프로토콜 주소 + 값 변환(Codec)'만 적으면 된다.

공통 키
  name, color
  gain, trim, phantom, invert
  hpf_on, hpf_freq
  eq_on, eq{1..4}_freq, eq{1..4}_gain, eq{1..4}_q
  gate_on, gate_thr, gate_range
  dyn_on, dyn_thr, dyn_ratio, dyn_attack, dyn_release, dyn_gain
  pan
  send{1..N}_level (0~1 페이더 위치), send{1..N}_on
  fader (0~1 페이더 위치), mute (bool)

값이 실제로 돌아온 파라미터만 UI 에 표시한다. 그래서 기종마다 없는 기능이 있어도
화면이 '빈 컨트롤'로 사용자를 속이지 않는다.
"""
import math
from typing import Any, Dict, List, Optional

# key: (라벨, 그룹, 단위, 최소, 최대, 스케일, 종류)
_BASE = {
    "name": ("이름", "info", "", None, None, "", "text"),
    "color": ("색상", "info", "", None, None, "", "color"),
    "gain": ("게인", "input", "dB", -12, 60, "lin", "num"),
    "trim": ("트림", "input", "dB", -18, 18, "lin", "num"),
    "phantom": ("+48V", "input", "", None, None, "", "bool"),
    "invert": ("위상 반전", "input", "", None, None, "", "bool"),
    "hpf_on": ("HPF", "input", "", None, None, "", "bool"),
    "hpf_freq": ("HPF 주파수", "input", "Hz", 20, 400, "log", "num"),
    "eq_on": ("EQ", "eq", "", None, None, "", "bool"),
    "gate_on": ("게이트", "gate", "", None, None, "", "bool"),
    "gate_thr": ("스레숄드", "gate", "dB", -80, 0, "lin", "num"),
    "gate_range": ("레인지", "gate", "dB", 3, 60, "lin", "num"),
    "dyn_on": ("컴프", "dyn", "", None, None, "", "bool"),
    "dyn_thr": ("스레숄드", "dyn", "dB", -60, 0, "lin", "num"),
    "dyn_ratio": ("레이시오", "dyn", ":1", 1, 20, "log", "num"),
    "dyn_attack": ("어택", "dyn", "ms", 0, 120, "lin", "num"),
    "dyn_release": ("릴리즈", "dyn", "ms", 5, 4000, "log", "num"),
    "dyn_gain": ("메이크업", "dyn", "dB", 0, 24, "lin", "num"),
    "pan": ("팬", "out", "", -100, 100, "lin", "num"),
    "fader": ("페이더", "out", "", 0, 1, "fader", "num"),
    "mute": ("뮤트", "out", "", None, None, "", "bool"),
}
for _b in range(1, 5):
    _BASE[f"eq{_b}_freq"] = (f"밴드{_b} 주파수", "eq", "Hz", 20, 20000, "log", "num")
    _BASE[f"eq{_b}_gain"] = (f"밴드{_b} 게인", "eq", "dB", -15, 15, "lin", "num")
    _BASE[f"eq{_b}_q"] = (f"밴드{_b} Q", "eq", "", 0.3, 10, "log", "num")


def schema_item(key: str, override: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    m = __import__("re").match(r"^send(\d+)_(level|on)$", key)
    if m:
        n, leaf = m.group(1), m.group(2)
        item = {"key": key, "label": f"BUS {n}" if leaf == "level" else f"BUS {n} ON", "group": "sends",
                "unit": "", "min": 0, "max": 1, "scale": "fader" if leaf == "level" else "",
                "kind": "num" if leaf == "level" else "bool", "bus": int(n)}
    elif key in _BASE:
        label, group, unit, lo, hi, scale, kind = _BASE[key]
        item = {"key": key, "label": label, "group": group, "unit": unit, "min": lo, "max": hi,
                "scale": scale, "kind": kind}
    else:
        return None
    if override:
        item.update(override)
    return item


# ------------------------------------------------------------------ 값 변환
class Codec:
    """공통 단위 값 <-> 프로토콜 값."""
    def to_wire(self, v):
        return v

    def from_wire(self, v):
        return v


class Lin(Codec):
    """0~1 정규화 값 <-> lo~hi 선형."""
    def __init__(self, lo, hi):
        self.lo, self.hi = lo, hi

    def to_wire(self, v):
        return max(0.0, min(1.0, (float(v) - self.lo) / (self.hi - self.lo)))

    def from_wire(self, v):
        return self.lo + float(v) * (self.hi - self.lo)


class Log(Codec):
    """0~1 정규화 값 <-> lo~hi 로그 (lo>hi 도 가능: X32 Q)."""
    def __init__(self, lo, hi):
        self.lo, self.hi = lo, hi

    def to_wire(self, v):
        v = max(min(self.lo, self.hi), min(max(self.lo, self.hi), float(v)))
        return math.log(v / self.lo) / math.log(self.hi / self.lo)

    def from_wire(self, v):
        return self.lo * (self.hi / self.lo) ** float(v)


class Enum(Codec):
    """정수 인덱스 <-> 값 목록 (가장 가까운 값으로)."""
    def __init__(self, values):
        self.values = list(values)

    def to_wire(self, v):
        v = float(v)
        return min(range(len(self.values)), key=lambda i: abs(self.values[i] - v))

    def from_wire(self, v):
        i = int(v)
        return self.values[i] if 0 <= i < len(self.values) else None


class Color(Codec):
    """콘솔의 색 번호 -> UI 색 이름 (mixer.js COLORS). 목록에 없거나 빈 이름이면 색 미지정."""
    def __init__(self, names, first=0):
        self.names, self.first = list(names), first

    def to_wire(self, v):
        return self.names.index(v) + self.first

    def from_wire(self, v):
        i = int(v) - self.first
        return self.names[i] if 0 <= i < len(self.names) else ""


class Bool(Codec):
    def __init__(self, invert=False):
        self.invert = invert

    def to_wire(self, v):
        b = bool(int(v)) if not isinstance(v, bool) else v
        return int(b != self.invert)

    def from_wire(self, v):
        return bool(int(float(v))) != self.invert


class Scale(Codec):
    """정수 배율 (Yamaha dB*100 등). neg_inf 이하는 sentinel 로."""
    def __init__(self, factor, lo=None, sentinel=None):
        self.factor, self.lo, self.sentinel = factor, lo, sentinel

    def to_wire(self, v):
        v = float(v)
        if self.lo is not None and v <= self.lo and self.sentinel is not None:
            return self.sentinel
        return int(round(v * self.factor))

    def from_wire(self, v):
        v = int(v)
        if self.sentinel is not None and v <= self.sentinel:
            return self.lo
        return v / self.factor


class FaderDB(Codec):
    """UI 페이더 위치(0~1) <-> dB (WING 처럼 dB 로 주고받는 콘솔)."""
    def __init__(self, floor=-144.0):
        self.floor = floor

    def to_wire(self, v):
        from .faderlaw import norm_to_db
        return max(norm_to_db(v), self.floor)

    def from_wire(self, v):
        from .faderlaw import db_to_norm
        try:
            return round(db_to_norm(float(v)), 4)
        except ValueError:  # '-oo' 같은 문자열
            return 0.0


class Text(Codec):
    def to_wire(self, v):
        return str(v)

    def from_wire(self, v):
        return str(v)


def keys_with_sends(base_keys: List[str], buses: int) -> List[str]:
    out = list(base_keys)
    for b in range(1, buses + 1):
        out += [f"send{b}_level", f"send{b}_on"]
    return out
