"""
OSC 기반 콘솔(WING, X32/X Air)의 채널 상세 파라미터 공통 처리.

드라이버는
  PARAM_MAP = { 공통키: (경로 접미사, Codec, 'f'|'i'|'s') }   # 접미사 안의 {b} 는 버스 번호
  strip_prefix(target) -> '/ch/01' 같은 접두어 (없으면 None)
  send_buses(target) -> 센드 버스 수
만 정의하면 조회/설정/응답 매핑을 이 믹스인이 처리한다.
"""
import re
from typing import Any, Dict, List, Optional, Tuple

from . import osc
from .strip import Codec


class OSCParamMixin:
    PARAM_MAP: Dict[str, Tuple[str, Codec, str]] = {}
    SEND_MAP: Dict[str, Tuple[str, Codec, str]] = {}  # 'level' / 'on' -> (접미사 with {b}, codec, type)

    def strip_prefix(self, target: str) -> Optional[str]:
        raise NotImplementedError

    def send_buses(self, target: str) -> int:
        return 0

    # 응답 주소 -> (target, key). 요청/설정할 때 채워 둔다.
    @property
    def _addr_index(self) -> Dict[str, Tuple[str, str]]:
        if not hasattr(self, "_addr_idx"):
            self._addr_idx = {}
        return self._addr_idx

    def _spec(self, key: str):
        if key in self.PARAM_MAP:
            return self.PARAM_MAP[key], {}
        m = re.match(r"^send(\d+)_(level|on)$", key)
        if m and m.group(2) in self.SEND_MAP:
            return self.SEND_MAP[m.group(2)], {"b": int(m.group(1))}
        return None, None

    def param_address(self, target: str, key: str) -> Optional[Tuple[str, Codec, str]]:
        prefix = self.strip_prefix(target)
        spec, fmt = self._spec(key)
        if not prefix or not spec:
            return None
        suffix, codec, typ = spec
        b = fmt.get("b", 0)
        kind_n = int(target.split("/")[1]) if "/" in target else 1
        addr = suffix.format(p=prefix, b=b, b2=f"{b:02d}", n=kind_n, n2=f"{kind_n:02d}", n0=kind_n - 1,
                             n03=f"{kind_n - 1:03d}")
        if not addr.startswith("/"):
            addr = f"{prefix}/{addr}"
        self._addr_index[addr] = (target, key)
        return addr, codec, typ

    def strip_keys(self, target: str) -> List[str]:
        if not self.strip_prefix(target):
            return super().strip_keys(target)
        keys = [k for k in self.PARAM_MAP if self.param_applies(target, k)]
        for b in range(1, self.send_buses(target) + 1):
            keys += [f"send{b}_{leaf}" for leaf in ("level", "on") if leaf in self.SEND_MAP]
        return keys

    def param_applies(self, target: str, key: str) -> bool:
        """채널 종류별로 없는 파라미터 걸러내기 (기본: 입력 채널 전용 키는 ch 에만)."""
        input_only = ("gain", "trim", "phantom", "invert", "hpf_on", "hpf_freq", "gate_on", "gate_thr", "gate_range")
        return target.startswith("ch/") or key not in input_only

    def request_strip(self, target: str):
        for key in self.strip_keys(target):
            a = self.param_address(target, key)
            if a:
                self.send(osc.encode(a[0]))

    def request_names(self, targets: List[str]):
        # 스트립 표시용: 이름 + 색 + 페이더 + 뮤트
        for t in targets:
            for key in ("name", "color", "fader", "mute"):
                a = self.param_address(t, key)
                if a:
                    self.send(osc.encode(a[0]))

    def set_param(self, target: str, key: str, value: Any):
        a = self.param_address(target, key)
        if not a:
            return super().set_param(target, key, value)
        addr, codec, typ = a
        wire = codec.to_wire(value)
        arg = float(wire) if typ == "f" else int(wire) if typ == "i" else str(wire)
        self.send(osc.encode(addr, [arg]))
        # 대부분의 콘솔은 보낸 값을 되돌려 주지 않으므로 다른 클라이언트 화면도 맞춰 준다
        self.emit_param(target, key, codec.from_wire(wire) if typ != "s" else wire)

    def pick_wire_value(self, vals: List[Any]):
        """응답 인자 중 실제 값 고르기. X32 는 값 하나. WING 은 ,sff(문자열, 정규화, 실제값)."""
        return vals[0]

    def try_param_reply(self, addr: str, vals: List[Any]) -> bool:
        hit = self._addr_index.get(addr)
        if not hit or not vals:
            return False
        target, key = hit
        _, codec, _ = self._spec(key)[0]
        try:
            self.emit_param(target, key, codec.from_wire(self.pick_wire_value(vals)))
        except (TypeError, ValueError):
            pass
        return True
