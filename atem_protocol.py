"""
Blackmagic ATEM 스위처 UDP 프로토콜 (포트 9910) 최소 구현.

외부 라이브러리(PyATEMMax, GPL) 없이 PGM 전환과 PGM/PVW 상태 읽기만 한다.
공개된 프로토콜 정리 자료를 바탕으로 직접 작성했다.

패킷 머리(12바이트)
  [0:2]   상위 5비트 = 플래그, 하위 11비트 = 패킷 전체 길이
  [2:4]   세션 ID
  [4:6]   확인(ACK)하는 상대 패킷 번호
  [6:10]  사용 안 함(0)
  [10:12] 이 패킷의 번호 (신뢰 전송일 때)
본문은 명령 블록의 연속: [길이 2][0 2][이름 4][데이터]
"""
import socket
import struct
import threading
import time

ATEM_PORT = 9910

# 첫 바이트 기준 플래그
FLAG_RELIABLE = 0x08      # 상대가 ACK 를 보내야 하는 패킷
FLAG_HELLO = 0x10         # 접속 시작
FLAG_RESEND = 0x20
FLAG_REQ_RESEND = 0x40
FLAG_ACK = 0x80

HEADER_LEN = 12
HELLO_SESSION = 0x53AB
TIMEOUT_SEC = 5.0         # 이 시간 동안 아무것도 안 오면 끊긴 것으로 보고 다시 접속


def build_header(flags: int, length: int, session: int, ack_id: int = 0, packet_id: int = 0) -> bytes:
    return struct.pack(">HHHIH", (flags << 8) | (length & 0x07FF), session, ack_id, 0, packet_id)


def parse_header(data: bytes):
    if len(data) < HEADER_LEN:
        return None
    word, session, ack_id, _, packet_id = struct.unpack(">HHHIH", data[:HEADER_LEN])
    return {
        "flags": (word >> 8) & 0xF8,
        "length": word & 0x07FF,
        "session": session,
        "ack_id": ack_id,
        "packet_id": packet_id,
    }


def hello_packet() -> bytes:
    # 널리 쓰이는 공개 구현들과 같은 바이트 (9번째 바이트 0x3a 포함)
    payload = bytes([0x01, 0, 0, 0, 0, 0, 0, 0])
    head = bytearray(build_header(FLAG_HELLO, HEADER_LEN + len(payload), HELLO_SESSION))
    head[9] = 0x3A
    return bytes(head) + payload


def ack_packet(session: int, ack_id: int) -> bytes:
    return build_header(FLAG_ACK, HEADER_LEN, session, ack_id)


def command_block(name: str, data: bytes) -> bytes:
    return struct.pack(">HH", 8 + len(data), 0) + name.encode("ascii") + data


def iter_commands(payload: bytes):
    off = 0
    while off + 8 <= len(payload):
        blen = struct.unpack(">H", payload[off:off + 2])[0]
        if blen < 8 or off + blen > len(payload):
            break
        yield payload[off + 4:off + 8].decode("ascii", "replace"), payload[off + 8:off + blen]
        off += blen


class AtemClient:
    """백그라운드 스레드에서 접속 유지, ACK 응답, PGM/PVW 상태 추적."""

    def __init__(self, port: int = ATEM_PORT):
        self.port = port
        self.ip = None
        self.sock = None
        self.session = HELLO_SESSION
        self.local_id = 0
        self.connected = False
        self.program_input = None
        self.preview_input = None
        self.detail = None        # atem_detail.AtemDetail (세부 설정). 받은 명령 블록을 모두 넘겨 준다
        self._last_rx = 0.0
        self._last_hello = 0.0
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()

    # --- 접속 관리 ---------------------------------------------------------
    def connect(self, ip: str, wait: float = 3.0) -> bool:
        self.disconnect()
        self.ip = ip
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.settimeout(0.2)
        self._stop.clear()
        self._send_hello()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        end = time.time() + wait
        while time.time() < end and not self.connected:
            time.sleep(0.05)
        return self.connected

    def disconnect(self):
        self._stop.set()
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=1)
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None
        self.connected = False

    def _send(self, data: bytes):
        if self.sock and self.ip:
            try:
                self.sock.sendto(data, (self.ip, self.port))
            except OSError as e:
                print(f"[ATEM] 전송 오류: {e}", flush=True)

    def _send_hello(self):
        self.session = HELLO_SESSION
        self.local_id = 0
        self._last_hello = time.time()
        self._send(hello_packet())

    def _run(self):
        while not self._stop.is_set():
            try:
                data, _ = self.sock.recvfrom(2048)
            except socket.timeout:
                data = None
            except OSError:
                break
            now = time.time()
            if data:
                self._last_rx = now
                self._handle(data)
            elif self.connected and now - self._last_rx > TIMEOUT_SEC:
                print(f"[ATEM] {self.ip} 응답 없음, 다시 접속합니다", flush=True)
                self.connected = False
            if not self.connected and now - self._last_hello > 2.0:
                self._send_hello()

    def _handle(self, data: bytes):
        h = parse_header(data)
        if h is None:
            return
        self.session = h["session"]
        if h["flags"] & FLAG_HELLO:
            # 스위처가 접속을 받아 줌. 번호 0 으로 ACK 하면 상태 전체를 보내기 시작한다
            self._send(ack_packet(self.session, 0))
            return
        if h["flags"] & FLAG_RELIABLE:
            self._send(ack_packet(self.session, h["packet_id"]))
        end = min(h["length"], len(data))
        if end > HEADER_LEN:
            for name, body in iter_commands(data[HEADER_LEN:end]):
                self._apply(name, body)

    def _apply(self, name: str, body: bytes):
        if self.detail is not None:
            self.detail.on_command(name, body)
        if name in ("PrgI", "PrvI") and len(body) >= 4 and body[0] == 0:   # M/E 1 만 본다
            src = struct.unpack(">H", body[2:4])[0]
            if name == "PrgI":
                self.program_input = src
            else:
                self.preview_input = src
        elif name == "InCm":   # 초기 상태 전송 완료
            if not self.connected:
                print(f"[ATEM] {self.ip} 연결 완료", flush=True)
            self.connected = True

    # --- 명령 --------------------------------------------------------------
    def _send_command(self, name: str, data: bytes) -> bool:
        if not self.connected:
            return False
        block = command_block(name, data)
        with self._lock:
            self.local_id = (self.local_id + 1) & 0x7FFF
            pkt = build_header(FLAG_RELIABLE, HEADER_LEN + len(block), self.session, 0, self.local_id) + block
        self._send(pkt)
        return True

    def set_program(self, source: int, me: int = 0) -> bool:
        return self._send_command("CPgI", struct.pack(">BBH", me, 0, int(source)))

    def set_preview(self, source: int, me: int = 0) -> bool:
        return self._send_command("CPvI", struct.pack(">BBH", me, 0, int(source)))
