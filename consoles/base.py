"""
모든 콘솔 드라이버의 공통 베이스.

server.py 가 쓰는 공개 API 는 기존과 동일하다:
    bind_broadcast(fn) / await start(ip) / stop() / await load_metadata()
    handle_recall(action, num, target) / handle_fader(target, val) / handle_mute(target, val)

바뀐 점
- 네트워크 I/O 는 전부 asyncio 로 처리한다. 이벤트 루프를 막는 time.sleep,
  블로킹 socket.recvfrom, 별도 스레드가 없다.
- 수신은 한 곳(콜백)에서만 한다. 예전 WING 처럼 _sync_loop 와 메타데이터 조회가
  같은 소켓의 recvfrom 을 서로 빼앗는 문제가 구조적으로 생기지 않는다.
- UDP 는 원격 주소에 connect 된 엔드포인트를 쓴다. 믹서가 '보낸 포트'로 답장하는
  OSC 콘솔(X32/XR)에서 피드백이 제대로 들어온다. 로컬 포트를 bind 하지 않으므로
  같은 포트 충돌도 없다.
- TCP 는 끊기면 지수 백오프로 자동 재접속한다.
- 연결 상태를 {"type":"console_status"} 로 UI 에 알린다.

대상(target) 문자열 규약 (UI / 매크로 공통):
    ch/N  aux/N  bus/N  mix/N  mtx/N  fx/N  dca/N  grp/N  main/1
드라이버가 지원하지 않는 대상은 조용히 무시하고 로그만 남긴다.
"""
import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("consoles")


def parse_target(target: str) -> Tuple[str, int]:
    """'ch/12' -> ('ch', 12). 'main' -> ('main', 1)."""
    parts = str(target).strip("/").split("/")
    kind = parts[0].lower()
    try:
        num = int(parts[1]) if len(parts) > 1 else 1
    except ValueError:
        num = 1
    return kind, num


def make_banks(inputs: int, extras: Iterable[Tuple[str, str, int]] = (), per_bank: int = 12) -> List[Dict]:
    """입력 채널 수와 (prefix, 표시명, 개수) 목록으로 UI 뱅크 구성을 만든다."""
    banks = []
    for start in range(1, inputs + 1, per_bank):
        end = min(start + per_bank - 1, inputs)
        banks.append({
            "id": f"{start}-{end}",
            "name": f"CH {start}-{end}",
            "channels": [{"id": f"ch/{i}", "name": f"CH {i}"} for i in range(start, end + 1)],
        })
    extra_channels = []
    for prefix, label, count in extras:
        if prefix == "main":
            extra_channels.append({"id": "main/1", "name": label})
        else:
            extra_channels += [{"id": f"{prefix}/{i}", "name": f"{label} {i}"} for i in range(1, count + 1)]
    if extra_channels:
        banks.append({"id": "master", "name": "BUS / DCA / MAIN", "channels": extra_channels})
    return banks


class BaseConsoleDriver(ABC):
    DEFAULT_PORT: int = 0
    MODEL_NAME: str = "Audio Console"
    # 이 드라이버가 실제로 할 수 있는 것. UI 가 버튼을 숨기거나 비활성화할 때 쓴다.
    CAPABILITIES: frozenset = frozenset({"fader", "mute", "recall"})
    # 실제 하드웨어로 검증되었는지. UI/로그에 "미검증" 표시용.
    VERIFIED: bool = False

    def __init__(self, target_ip: str, port: Optional[int] = None, name: Optional[str] = None,
                 options: Optional[Dict[str, Any]] = None):
        self.name = name or self.MODEL_NAME
        self.target_ip = target_ip
        self.port = int(port) if port else self.DEFAULT_PORT
        self.options: Dict[str, Any] = dict(options or {})
        self.broadcast: Optional[Callable] = None
        self.running = False
        self.connected = False
        self._tasks: List[asyncio.Task] = []

        self.show_name = self.name
        self.snapshots: Dict[int, str] = {}
        self.current_idx: Optional[int] = None
        self.current_name = ""

    # ------------------------------------------------------------------ 공통
    def bind_broadcast(self, broadcast_fn: Callable):
        self.broadcast = broadcast_fn

    def emit(self, msg: Dict[str, Any]):
        if self.broadcast is not None:
            try:
                self.broadcast(msg)
            except Exception as e:  # 브로드캐스트 실패가 드라이버를 죽이면 안 됨
                log.warning("[%s] broadcast 실패: %s", self.name, e)

    def emit_log(self, text: str):
        print(f"[{self.name}] {text}", flush=True)
        self.emit({"type": "system", "log": f"[{self.name}] {text}"})

    def set_connected(self, state: bool):
        if state != self.connected:
            self.connected = state
            self.emit({"type": "console_status", "model": self.name, "connected": state,
                       "verified": self.VERIFIED})
            print(f"[{self.name}] {'연결됨' if state else '연결 끊김'} ({self.target_ip}:{self.port})", flush=True)

    def emit_fader(self, target: str, norm: float):
        self.emit({"type": "fader", "target": target, "value": round(max(0.0, min(1.0, norm)), 3)})

    def emit_mute(self, target: str, muted: bool):
        self.emit({"type": "mute", "target": target, "value": 1 if muted else 0})

    def emit_scene(self):
        self.emit({"type": "status_update", "current_idx": self.current_idx, "current_name": self.current_name})

    def spawn(self, coro) -> asyncio.Task:
        """백그라운드 코루틴 실행. stop() 시 일괄 취소된다."""
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.append(task)
        task.add_done_callback(lambda t: self._tasks.remove(t) if t in self._tasks else None)
        return task

    def schedule_metadata(self, delay: float = 0.4):
        """이름 응답이 연달아 올 때 메타데이터 브로드캐스트를 한 번으로 묶는다."""
        if getattr(self, "_meta_pending", False):
            return
        self._meta_pending = True

        async def _later():
            await asyncio.sleep(delay)
            self._meta_pending = False
            await self.load_metadata()
        self.spawn(_later())

    def banks(self) -> List[Dict]:
        """기본 뱅크. 드라이버가 채널 수에 맞게 오버라이드."""
        return make_banks(16, [("dca", "DCA", 8), ("main", "MAIN L/R", 1)])

    def snapshot_list(self) -> List[Dict]:
        names = self.options.get("snapshot_names")
        if names:  # hub_config 의 console_options.snapshot_names 가 있으면 우선
            return [{"id": i + 1, "name": n} for i, n in enumerate(names)]
        return [{"id": k, "name": v} for k, v in sorted(self.snapshots.items())]

    async def load_metadata(self):
        self.emit({
            "type": "metadata",
            "model": self.name,
            "capabilities": sorted(self.CAPABILITIES),
            "verified": self.VERIFIED,
            "connected": self.connected,
            "show_name": self.show_name,
            "current_idx": self.current_idx,
            "current_name": self.current_name,
            "snapshots": self.snapshot_list(),
            "banks": self.banks(),
        })

    # ------------------------------------------------------------ 생명주기
    async def start(self, target_ip: Optional[str] = None):
        if target_ip:
            self.target_ip = target_ip
        self.running = True
        await self.open_transport()
        await self.on_connected_once()

    def stop(self):
        self.running = False
        for t in list(self._tasks):
            t.cancel()
        self._tasks.clear()
        self.close_transport()
        self.set_connected(False)

    async def on_connected_once(self):
        """start() 직후 한 번. 기본은 메타데이터 브로드캐스트."""
        await self.load_metadata()

    @abstractmethod
    async def open_transport(self): ...

    @abstractmethod
    def close_transport(self): ...

    # --------------------------------------------------------- 제어 API
    @abstractmethod
    def handle_recall(self, action: str, num: Optional[int] = None, target: Optional[str] = None): ...

    @abstractmethod
    def handle_fader(self, target: str, val: float): ...

    @abstractmethod
    def handle_mute(self, target: str, val: int): ...

    def unsupported(self, what: str, target: str = ""):
        print(f"[{self.name}] 미지원 명령: {what} {target}", flush=True)

    # ------------------------------------------------------ 채널 상세 (strip)
    # 드라이버가 오버라이드한다. 기본은 페이더/뮤트만 있는 스트립.
    PARAM_OVERRIDES: Dict[str, Dict[str, Any]] = {}

    def strip_keys(self, target: str) -> List[str]:
        return ["fader", "mute"]

    def strip_schema(self, target: str) -> List[Dict[str, Any]]:
        from .strip import schema_item
        items = [schema_item(k, self.PARAM_OVERRIDES.get(k)) for k in self.strip_keys(target)]
        return [i for i in items if i]

    def request_strip(self, target: str):
        """스트립의 현재 값을 콘솔에 요청. 값은 emit_param 으로 비동기 도착."""

    def set_param(self, target: str, key: str, value: Any):
        if key == "fader":
            return self.handle_fader(target, float(value))
        if key == "mute":
            return self.handle_mute(target, 1 if value in (1, True, "1", "true") else 0)
        self.unsupported(f"param {key}", target)

    def emit_param(self, target: str, key: str, value: Any):
        self.emit({"type": "mixer_param", "target": target, "key": key, "value": value})

    def request_names(self, targets: List[str]):
        """채널 이름 일괄 요청 (지원 드라이버만)."""

    def set_meters(self, on: bool):
        """레벨 미터 스트림 켜기/끄기 (지원 드라이버만)."""

    def emit_meters(self, values: Dict[str, float]):
        """values: target -> dBFS (-90 이하는 -90)."""
        self.emit({"type": "mixer_meters", "values": {k: round(max(-90.0, v), 1) for k, v in values.items()}})


# ====================================================================== UDP
class _UDPProto(asyncio.DatagramProtocol):
    def __init__(self, driver: "UDPConsoleDriver"):
        self.driver = driver

    def datagram_received(self, data, addr):
        self.driver.set_connected(True)
        self.driver._last_rx = asyncio.get_running_loop().time()
        try:
            self.driver.on_datagram(data)
        except Exception as e:
            print(f"[{self.driver.name}] 수신 처리 오류: {e}", flush=True)

    def error_received(self, exc):
        # 대상 IP 에 아무도 없으면 ICMP unreachable 이 여기로 온다.
        self.driver.set_connected(False)


class UDPConsoleDriver(BaseConsoleDriver):
    """connect 된 UDP 엔드포인트 + keepalive + 무응답 감지."""
    KEEPALIVE_INTERVAL: float = 5.0
    RX_TIMEOUT: float = 12.0  # 이 시간 동안 아무 응답이 없으면 끊김으로 표시

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.transport: Optional[asyncio.DatagramTransport] = None
        self._last_rx = 0.0

    async def open_transport(self):
        loop = asyncio.get_running_loop()
        self.transport, _ = await loop.create_datagram_endpoint(
            lambda: _UDPProto(self), remote_addr=(self.target_ip, self.port))
        self.spawn(self._keepalive_loop())

    def close_transport(self):
        if self.transport:
            self.transport.close()
            self.transport = None

    def send(self, data: bytes):
        if self.transport:
            try:
                self.transport.sendto(data)
            except Exception as e:
                print(f"[{self.name}] 송신 오류: {e}", flush=True)

    async def _keepalive_loop(self):
        loop = asyncio.get_running_loop()
        while self.running:
            try:
                self.keepalive()
            except Exception as e:
                print(f"[{self.name}] keepalive 오류: {e}", flush=True)
            await asyncio.sleep(self.KEEPALIVE_INTERVAL)
            if self._last_rx and loop.time() - self._last_rx > self.RX_TIMEOUT:
                self.set_connected(False)

    def keepalive(self):
        """주기적으로 보낼 메시지 (X32 의 /xremote 등). 응답을 유도해 연결 상태도 판단한다."""

    def on_datagram(self, data: bytes):
        """수신 패킷 처리 (오버라이드)."""


# ====================================================================== TCP
class TCPConsoleDriver(BaseConsoleDriver):
    """자동 재접속 TCP 스트림. 수신은 _reader_loop 한 곳에서만."""
    CONNECT_TIMEOUT = 3.0
    KEEPALIVE_INTERVAL: Optional[float] = None

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None

    async def open_transport(self):
        self.spawn(self._connection_loop())
        # 첫 연결은 짧게 기다려 준다(메타데이터가 바로 나가도록). 실패해도 백그라운드에서 계속 재시도.
        for _ in range(int(self.CONNECT_TIMEOUT * 10)):
            if self.connected:
                break
            await asyncio.sleep(0.1)

    def close_transport(self):
        if self.writer:
            try:
                self.writer.close()
            except Exception:
                pass
        self.reader = self.writer = None

    def send(self, data: bytes):
        if not self.writer or self.writer.is_closing():
            print(f"[{self.name}] 미연결 상태라 전송 생략", flush=True)
            return
        try:
            self.writer.write(data)
        except Exception as e:
            print(f"[{self.name}] 송신 오류: {e}", flush=True)

    async def _connection_loop(self):
        backoff = 1.0
        while self.running:
            try:
                self.reader, self.writer = await asyncio.wait_for(
                    asyncio.open_connection(self.target_ip, self.port), self.CONNECT_TIMEOUT)
                backoff = 1.0
                self.set_connected(True)
                await self.on_tcp_connected()
                ka = self.spawn(self._tcp_keepalive()) if self.KEEPALIVE_INTERVAL else None
                await self.reader_loop(self.reader)
                if ka:
                    ka.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[{self.name}] TCP 접속 실패/끊김: {e!r}", flush=True)
            self.close_transport()
            self.set_connected(False)
            if not self.running:
                break
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 15.0)

    async def _tcp_keepalive(self):
        while self.running and self.connected:
            await asyncio.sleep(self.KEEPALIVE_INTERVAL)
            self.keepalive()

    def keepalive(self):
        """TCP keepalive 메시지 (선택)."""

    async def on_tcp_connected(self):
        """(재)접속 직후 호출. 초기 상태 조회 등."""

    async def reader_loop(self, reader: asyncio.StreamReader):
        """기본: 줄 단위 텍스트 프로토콜. 바이너리 프로토콜은 오버라이드."""
        while self.running:
            line = await reader.readline()
            if not line:
                return  # EOF -> 재접속
            self.on_line(line.decode("utf-8", errors="replace").rstrip("\r\n"))

    def on_line(self, line: str):
        """텍스트 한 줄 수신 처리 (오버라이드)."""
