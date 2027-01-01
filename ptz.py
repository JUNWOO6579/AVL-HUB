import socket
import struct
import threading

try:
    import serial
except ImportError:
    serial = None

class PTZController:
    """
    통합 PTZ 제어 엔진
    - VISCA over IP (기본 포트 52381)
    - PELCO-D / VISCA RS422 Serial
    """
    def __init__(self, mode="IP", serial_port="COM3", baudrate=9600):
        self.mode = mode
        self.serial_port = serial_port
        self.baudrate = baudrate
        self.udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp_sock.settimeout(1.0)
        self.ser = None
        self.io_lock = threading.Lock()  # RS422 선을 세부 설정(ptz_detail)과 나눠 쓸 때

        if self.mode == "RS422":
            self.init_serial()

    def init_serial(self):
        if not serial:
            print("[PTZ] pyserial 모듈이 설치되어 있지 않습니다.")
            return
        try:
            if self.ser and self.ser.is_open:
                self.ser.close()
            self.ser = serial.Serial(
                port=self.serial_port,
                baudrate=self.baudrate,
                timeout=0.1
            )
            print(f"[*] PTZ 시리얼 오픈 성공: {self.serial_port} @ {self.baudrate}")
        except Exception as e:
            print(f"[PTZ SERIAL ERR] {e}")

    def update_config(self, mode, serial_port, baudrate):
        self.mode = mode
        self.serial_port = serial_port
        self.baudrate = baudrate
        if self.mode == "RS422":
            self.init_serial()
        else:
            self.close_serial()

    # ------------------------------------------------------------------
    # 공통 송신: VISCA 본문(주소 바이트 제외)을 받아 모드별로 전송
    #   - RS422: 0x80 + 카메라 번호
    #   - IP   : 0x81, 카메라별 "proto" 가 "sony" 면 VISCA-over-IP 헤더(8바이트) 추가
    #            (Sony 정품/일부 기종은 헤더 필수, PTZOptics·중국산 대부분은 raw 로 동작)
    # ------------------------------------------------------------------
    _seq = 0

    def _send(self, cam_num: int, body: bytes, cam_table: dict, label: str = ""):
        if self.mode == "RS422":
            if not self.ser or not self.ser.is_open:
                self.init_serial()
            if self.ser and self.ser.is_open:
                try:
                    with self.io_lock:
                        self.ser.write(bytes([0x80 + int(cam_num)]) + body)
                    print(f"[PTZ RS422] CAM {cam_num} {label}")
                except Exception as e:
                    print(f"[PTZ RS422 ERR] {e}")
            return

        cam_info = cam_table.get(str(cam_num)) or {}
        if not cam_info.get("ip"):
            print(f"[PTZ] CAM {cam_num} IP 미설정. 하드웨어 설정 > 장비 찾기에서 입력하세요.")
            return
        packet = bytes([0x81]) + body
        if cam_info.get("proto") == "sony":
            PTZController._seq = (PTZController._seq + 1) & 0xFFFFFFFF
            packet = b"\x01\x00" + struct.pack(">H", len(packet)) + struct.pack(">I", PTZController._seq) + packet
        try:
            self.udp_sock.sendto(packet, (cam_info["ip"], int(cam_info.get("port", 52381))))
            print(f"[PTZ IP] CAM {cam_num} ({cam_info['ip']}) {label}")
        except Exception as e:
            print(f"[PTZ IP ERR] {e}")

    @staticmethod
    def _preset_byte(preset_num) -> int:
        """화면 번호를 그대로 카메라 메모리 번호로 쓴다 (AVMatrix 조이스틱 컨트롤러와 같은 번호).
        0번은 전원을 켤 때 자동으로 가는 위치인 기종이 있고, 0xFF 는 VISCA 끝 표시라 254 까지만 쓴다"""
        return max(0, min(254, int(preset_num)))

    def send_preset(self, cam_num: int, preset_num: int, cam_table: dict):
        p_hex = self._preset_byte(preset_num)
        self._send(cam_num, bytes([0x01, 0x04, 0x3F, 0x02, p_hex, 0xFF]), cam_table, f"-> Preset {preset_num}")

    def store_preset(self, cam_num: int, preset_num: int, cam_table: dict):
        p_hex = self._preset_byte(preset_num)
        self._send(cam_num, bytes([0x01, 0x04, 0x3F, 0x01, p_hex, 0xFF]), cam_table, f"Preset {preset_num} 저장")

    _DIRS = {
        "up": (0x03, 0x01), "down": (0x03, 0x02), "left": (0x01, 0x03), "right": (0x02, 0x03),
        "upleft": (0x01, 0x01), "upright": (0x02, 0x01), "downleft": (0x01, 0x02), "downright": (0x02, 0x02),
        "stop": (0x03, 0x03),
    }

    def move(self, cam_num: int, direction: str, speed: int, cam_table: dict):
        xx, yy = self._DIRS.get(direction, (0x03, 0x03))
        # 천장에 거꾸로 단 카메라 등: 카메라별로 좌우/상하 조작 방향을 뒤집는다 (01 <-> 02, 정지 03 은 그대로)
        cam = cam_table.get(str(cam_num)) or {}
        if cam.get("inv_pan") and xx != 0x03:
            xx ^= 0x03
        if cam.get("inv_tilt") and yy != 0x03:
            yy ^= 0x03
        pan_sp = max(1, min(0x18, int(speed)))
        tilt_sp = max(1, min(0x14, int(speed)))
        self._send(cam_num, bytes([0x01, 0x06, 0x01, pan_sp, tilt_sp, xx, yy, 0xFF]), cam_table, f"move {direction} ({speed})")

    def zoom(self, cam_num: int, direction: str, speed: int, cam_table: dict):
        sp = max(0, min(7, int(speed)))
        code = {"in": 0x20 | sp, "out": 0x30 | sp}.get(direction, 0x00)
        self._send(cam_num, bytes([0x01, 0x04, 0x07, code, 0xFF]), cam_table, f"zoom {direction}")

    def focus(self, cam_num: int, mode: str, cam_table: dict):
        if mode == "auto":
            body = bytes([0x01, 0x04, 0x38, 0x02, 0xFF])
        elif mode == "manual":
            body = bytes([0x01, 0x04, 0x38, 0x03, 0xFF])
        else:
            code = {"far": 0x02, "near": 0x03}.get(mode, 0x00)
            body = bytes([0x01, 0x04, 0x08, code, 0xFF])
        self._send(cam_num, body, cam_table, f"focus {mode}")

    def home(self, cam_num: int, cam_table: dict):
        self._send(cam_num, bytes([0x01, 0x06, 0x04, 0xFF]), cam_table, "home")

    def close_serial(self):
        if self.ser and self.ser.is_open:
            self.ser.close()

    def close(self):
        self.close_serial()
        self.udp_sock.close()