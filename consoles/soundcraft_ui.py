"""
Soundcraft Ui12 / Ui16 / Ui24R — 믹서 내장 웹서버(포트 80)의 WebSocket, 텍스트 메시지.

  보내기:  3:::SETD^i.<0부터 채널>.mix^<0~1>      입력 페이더
           3:::SETD^i.<n>.mute^<1|0>
           3:::SETD^m.mix^<0~1>                    메인
           3:::LOADSNAPSHOT^<쇼 이름>^<스냅샷 이름>
           3:::ALIVE                               keepalive (1~2초마다)
  받기:    접속하면 전체 상태를 SETD^키^값 줄로 쏟아 주고, 이후 변경분을 보낸다.

출처: fmalcher/soundcraft-ui 라이브러리 문서(Harman 이 일부 공개한 프로토콜 기반).
미검증: WebSocket 경로, 스냅샷 로드 문법, DCA(v.N) 키는 실기 확인 필요.
스냅샷 리콜은 '이름' 기반이라 hub_config 의 console_options 에 show / snapshot_names 를 적어야 한다.
"""
import asyncio
import re
from typing import Optional

from .base import BaseConsoleDriver, make_banks, parse_target

try:
    import websockets
except ImportError:  # server.py 가 이미 websockets 를 쓰므로 보통은 있음
    websockets = None


class SoundcraftUiDriver(BaseConsoleDriver):
    DEFAULT_PORT = 80
    MODEL_NAME = "Soundcraft Ui"
    CAPABILITIES = frozenset({"fader", "mute", "recall", "feedback"})
    INPUTS = 24

    PREFIX = {"ch": "i", "aux": "a", "fx": "f", "dca": "v", "sub": "s", "grp": "s"}

    def __init__(self, target_ip="10.10.1.1", port=None, name=None, options=None):
        super().__init__(target_ip, port, name, options)
        self.ws = None
        self.inputs = int(self.options.get("inputs", self.INPUTS))

    def banks(self):
        return make_banks(self.inputs, [("aux", "AUX", 8), ("dca", "DCA", 6), ("main", "MASTER", 1)])

    async def open_transport(self):
        if websockets is None:
            self.emit_log("websockets 패키지가 없어 연결할 수 없습니다")
            return
        self.spawn(self._loop())
        for _ in range(30):
            if self.connected:
                break
            await asyncio.sleep(0.1)

    def close_transport(self):
        ws, self.ws = self.ws, None
        if ws:
            try:
                asyncio.get_running_loop().create_task(ws.close())
            except RuntimeError:
                pass

    async def _loop(self):
        backoff = 1.0
        url = f"ws://{self.target_ip}:{self.port}" if self.port != 80 else f"ws://{self.target_ip}"
        while self.running:
            try:
                async with websockets.connect(url, open_timeout=3, ping_interval=None) as ws:
                    self.ws = ws
                    self.set_connected(True)
                    backoff = 1.0
                    ka = self.spawn(self._alive())
                    async for msg in ws:
                        for line in str(msg).split("\n"):
                            self.on_line(line)
                    ka.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[{self.name}] 접속 실패/끊김: {e!r}", flush=True)
            self.ws = None
            self.set_connected(False)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 15.0)

    async def _alive(self):
        while self.ws:
            self._raw("ALIVE")
            await asyncio.sleep(1.5)

    def _raw(self, body: str):
        if not self.ws:
            return
        try:
            asyncio.get_running_loop().create_task(self.ws.send("3:::" + body))
        except Exception as e:
            print(f"[{self.name}] 송신 오류: {e}", flush=True)

    def _key(self, target, leaf):
        kind, n = parse_target(target)
        if kind == "main":
            return f"m.{leaf}"
        p = self.PREFIX.get(kind)
        return f"{p}.{n - 1}.{leaf}" if p else None

    def handle_fader(self, target, val):
        k = self._key(target, "mix")
        if not k:
            return self.unsupported("fader", target)
        self._raw(f"SETD^{k}^{max(0.0, min(1.0, float(val))):.4f}")

    def handle_mute(self, target, val):
        k = self._key(target, "mute")
        if not k:
            return self.unsupported("mute", target)
        self._raw(f"SETD^{k}^{1 if int(val) == 1 else 0}")

    def handle_recall(self, action, num=None, target=None):
        show = self.options.get("show") or self.show_name
        names = self.options.get("snapshot_names") or []
        if action in ("next", "prev"):
            cur = self.current_idx or 1
            num = max(1, cur + (1 if action == "next" else -1))
        if isinstance(target, str) and target and action == "load_name":
            snap = target
        elif num is not None and 1 <= int(num) <= len(names):
            snap = names[int(num) - 1]
        else:
            return self.emit_log("스냅샷 이름을 모름: console_options.snapshot_names 설정 필요")
        self._raw(f"LOADSNAPSHOT^{show}^{snap}")
        self.current_idx = int(num) if num is not None else self.current_idx
        self.current_name = snap
        self.emit_scene()

    _re = re.compile(r"^(?:3:::)?SET[DS]\^([^^]+)\^(.*)$")

    def on_line(self, line):
        m = self._re.match(line.strip())
        if not m:
            return
        key, val = m.group(1), m.group(2)
        if key == "var.currentShow":
            self.show_name = val
            return
        if key == "var.currentSnapshot":
            self.current_name = val
            self.emit_scene()
            return
        parts = key.split(".")
        rev = {v: k for k, v in self.PREFIX.items() if k not in ("grp",)}
        try:
            if parts[0] == "m" and parts[1] in ("mix", "mute"):
                target, leaf = "main/1", parts[1]
            elif parts[0] in rev and len(parts) == 3 and parts[2] in ("mix", "mute"):
                target, leaf = f"{rev[parts[0]]}/{int(parts[1]) + 1}", parts[2]
            else:
                return
            if leaf == "mix":
                self.emit_fader(target, float(val))
            else:
                self.emit_mute(target, int(float(val)) == 1)
        except (ValueError, IndexError):
            pass
