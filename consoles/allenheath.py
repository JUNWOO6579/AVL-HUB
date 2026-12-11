"""
Allen & Heath — MIDI over TCP (공식 공개 프로토콜, 기본 TCP 51325, TLS 버전은 51327).

두 계열:
  1) dLive / Avantis : 채널 종류별로 MIDI 채널 오프셋(N..N+4), 뮤트 = Note On, 레벨 = NRPN 0x17 (7비트)
  2) SQ / Qu-5/6/7 / CQ : NRPN MSB/LSB 파라미터 번호 + 14비트 값(VC/VF)

공통: 씬 리콜 = Bank select (BN 00 BK) + Program change (CN PG), PG = 씬번호-1, 뱅크당 128개.
'MIDI 채널'은 콘솔 설정의 MIDI 채널과 같아야 한다 (기본 1 -> options.midi_channel).

출처: dLive MIDI Over TCP Protocol V1.9, SQ MIDI Protocol Issue 5, Qu-5/6/7 MIDI Protocol Issue 2.
미검증: 모든 값은 문서 기준. 특히 dLive 레벨 7비트 표는 0 dB=0x6B, -20 dB=0x43, +10 dB=0x7F
세 점만 확인해 그 사이를 dB당 2스텝으로 근사했다. SQ/Qu 의 DCA·메인 레벨 NRPN 주소도 확인 필요.
"""
from typing import Optional

from .base import TCPConsoleDriver, make_banks, parse_target
from .faderlaw import db_to_norm, norm_to_db


def scene_recall_bytes(ch: int, scene: int) -> bytes:
    s = max(1, int(scene)) - 1
    bank, prog = divmod(s, 128)
    return bytes([0xB0 | ch, 0x00, bank, 0xC0 | ch, prog])


class _AHBase(TCPConsoleDriver):
    DEFAULT_PORT = 51325
    CAPABILITIES = frozenset({"fader", "mute", "recall"})
    SCENES = 300

    def __init__(self, target_ip="192.168.1.70", port=None, name=None, options=None):
        super().__init__(target_ip, port, name, options)
        self.midi_ch = max(0, min(15, int(self.options.get("midi_channel", 1)) - 1))

    def snapshot_list(self):
        return super().snapshot_list() or [{"id": i, "name": f"Scene {i}"} for i in range(1, self.SCENES + 1)]

    def handle_recall(self, action, num=None, target=None):
        if action in ("next", "prev"):
            cur = self.current_idx or 1
            num = max(1, cur + (1 if action == "next" else -1))
        if num is None:
            return
        self.current_idx = int(num)
        self.send(scene_recall_bytes(self.midi_ch, self.current_idx))
        self.emit_scene()

    async def reader_loop(self, reader):
        # 콘솔이 보내는 MIDI 를 소비만 한다 (피드백 파싱은 2단계 과제).
        while self.running:
            data = await reader.read(1024)
            if not data:
                return
            self.on_midi(data)

    def on_midi(self, data: bytes):
        pass


# ================================================================ dLive / Avantis
class AHdLiveDriver(_AHBase):
    MODEL_NAME = "Allen & Heath dLive"
    SCENES = 500

    # kind -> (MIDI 채널 오프셋, 시작 CH, 최대 개수)
    MAP = {
        "ch": (0, 0x00, 128),
        "grp": (1, 0x00, 62),
        "aux": (2, 0x00, 62), "mix": (2, 0x00, 62),
        "mtx": (3, 0x00, 62),
        "fx": (4, 0x00, 16),
        "main": (4, 0x30, 6),
        "dca": (4, 0x36, 24),
        "mutegrp": (4, 0x4E, 8),
    }

    def banks(self):
        return make_banks(48, [("aux", "AUX", 12), ("dca", "DCA", 12), ("main", "MAIN", 1)])

    def _addr(self, target):
        kind, n = parse_target(target)
        m = self.MAP.get(kind)
        if not m or not 1 <= n <= m[2]:
            return None
        off, base, _ = m
        return (self.midi_ch + off) & 0x0F, base + n - 1

    @staticmethod
    def db_to_lv(db: float) -> int:
        if db == float("-inf") or db < -53.0:
            return 0
        return max(0, min(0x7F, int(round(0x6B + 2.0 * db))))

    def handle_fader(self, target, val):
        a = self._addr(target)
        if not a:
            return self.unsupported("fader", target)
        ch, cc = a
        lv = self.db_to_lv(norm_to_db(val))
        self.send(bytes([0xB0 | ch, 0x63, cc, 0xB0 | ch, 0x62, 0x17, 0xB0 | ch, 0x06, lv]))

    def handle_mute(self, target, val):
        a = self._addr(target)
        if not a:
            return self.unsupported("mute", target)
        ch, cc = a
        vel = 0x7F if int(val) == 1 else 0x3F
        self.send(bytes([0x90 | ch, cc, vel, 0x90 | ch, cc, 0x00]))

    def on_midi(self, data):
        # 뮤트 피드백: 9N CH VEL (vel>=0x40 = 뮤트) — 간단 파싱
        i = 0
        while i + 2 < len(data):
            st = data[i]
            if st & 0xF0 == 0x90 and data[i + 2] != 0:
                ch_off = ((st & 0x0F) - self.midi_ch) & 0x0F
                for kind, (off, base, cnt) in self.MAP.items():
                    if off == ch_off and base <= data[i + 1] < base + cnt:
                        self.emit_mute(f"{kind}/{data[i + 1] - base + 1}", data[i + 2] >= 0x40)
                        break
                i += 3
            else:
                i += 1


class AHAvantisDriver(AHdLiveDriver):
    MODEL_NAME = "Allen & Heath Avantis"
    MAP = dict(AHdLiveDriver.MAP, ch=(0, 0x00, 64), dca=(4, 0x36, 16))


# ================================================================ SQ / Qu-5/6/7 / CQ
class AHSQDriver(_AHBase):
    MODEL_NAME = "Allen & Heath SQ"
    SCENES = 300
    INPUTS = 48
    # kind -> (mute MSB, mute LSB 시작, 개수)
    MUTE = {"ch": (0x00, 0x00, 48), "main": (0x00, 0x44, 1), "aux": (0x00, 0x45, 12), "mix": (0x00, 0x45, 12),
            "grp": (0x00, 0x30, 12), "mtx": (0x00, 0x55, 3), "dca": (0x02, 0x00, 8)}
    # kind -> (level MSB, LSB 시작, 개수)  'to LR' 레벨
    LEVEL = {"ch": (0x40, 0x00, 48), "main": (0x4F, 0x00, 1), "dca": (0x4F, 0x20, 8)}
    ZERO_DB = 15196  # 선형 테이퍼에서 0 dB (0x76 0x5C)

    def banks(self):
        return make_banks(self.INPUTS, [("aux", "MIX", 12), ("dca", "DCA", 8), ("main", "LR", 1)])

    def _nrpn(self, msb, lsb, vc, vf):
        c = 0xB0 | self.midi_ch
        self.send(bytes([c, 0x63, msb, c, 0x62, lsb, c, 0x06, vc, c, 0x26, vf]))

    def _lookup(self, table, target):
        kind, n = parse_target(target)
        m = table.get(kind)
        if not m or not 1 <= n <= m[2]:
            return None
        return m[0], m[1] + n - 1

    def norm_to_value(self, pos: float) -> int:
        """UI 위치 -> 14비트 선형 테이퍼 값. UI 0.75(=0 dB) 가 콘솔 0 dB 에 오도록 2구간 선형 근사."""
        p = max(0.0, min(1.0, float(pos)))
        if p <= 0.75:
            return int(p / 0.75 * self.ZERO_DB)
        return int(self.ZERO_DB + (p - 0.75) / 0.25 * (16383 - self.ZERO_DB))

    def handle_fader(self, target, val):
        a = self._lookup(self.LEVEL, target)
        if not a:
            return self.unsupported("fader", target)
        v = self.norm_to_value(val)
        self._nrpn(a[0], a[1], (v >> 7) & 0x7F, v & 0x7F)

    def handle_mute(self, target, val):
        a = self._lookup(self.MUTE, target)
        if not a:
            return self.unsupported("mute", target)
        self._nrpn(a[0], a[1], 0x00, 0x01 if int(val) == 1 else 0x00)

    def on_midi(self, data):
        # NRPN 피드백 파싱: 63 MSB / 62 LSB / 06 VC / 26 VF
        st = getattr(self, "_nrpn_state", {})
        i = 0
        while i + 2 < len(data):
            if data[i] & 0xF0 == 0xB0:
                st[data[i + 1]] = data[i + 2]
                if data[i + 1] == 0x26 and 0x63 in st and 0x62 in st and 0x06 in st:
                    self._on_nrpn(st[0x63], st[0x62], (st[0x06] << 7) | st[0x26])
                i += 3
            else:
                i += 1
        self._nrpn_state = st

    def _on_nrpn(self, msb, lsb, value):
        for table, is_mute in ((self.MUTE, True), (self.LEVEL, False)):
            for kind, (m, base, cnt) in table.items():
                if m == msb and base <= lsb < base + cnt:
                    tgt = f"{kind}/{lsb - base + 1}"
                    if is_mute:
                        self.emit_mute(tgt, value & 0x7F == 1)
                    else:
                        pos = value / self.ZERO_DB * 0.75 if value <= self.ZERO_DB else \
                            0.75 + (value - self.ZERO_DB) / (16383 - self.ZERO_DB) * 0.25
                        self.emit_fader(tgt, pos)
                    return


class AHQuDriver(AHSQDriver):
    MODEL_NAME = "Allen & Heath Qu-5/6/7"
    SCENES = 300
    INPUTS = 32
    MUTE = {"ch": (0x00, 0x00, 32), "main": (0x00, 0x44, 1), "aux": (0x00, 0x45, 12), "mix": (0x00, 0x45, 12),
            "mtx": (0x00, 0x55, 3), "dca": (0x02, 0x00, 8), "grp": (0x04, 0x00, 8)}
    LEVEL = {"ch": (0x40, 0x00, 32)}


class AHCQDriver(AHQuDriver):
    MODEL_NAME = "Allen & Heath CQ"
    INPUTS = 16  # CQ-12T=8, CQ-18T=16, CQ-20B=16 (옵션 inputs 로 조정 가능)
