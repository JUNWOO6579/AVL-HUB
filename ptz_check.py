"""
PTZ 카메라 연결 확인 (관리자 화면 > 카메라 메뉴 > 연결 확인)

카메라마다 VISCA over IP 의 포트와 전송 방식(raw / Sony 헤더)이 다른데, UDP 라서 틀려도 오류가 나지 않는다.
읽기 전용 질의(전원 상태 / 버전)를 여러 조합으로 보내고, 답이 온 조합을 알려준다. 카메라는 움직이지 않는다.

  - AVMatrix, FoMaKo, PTZOptics 등 : UDP 1259, raw
  - Sony 및 호환 모드              : UDP 52381, Sony 헤더(8바이트)
"""
import ipaddress
import select
import socket
import struct
import time

from discovery import local_networks

CANDIDATES = [(1259, "raw"), (52381, "sony"), (52381, "raw"), (3001, "raw")]
PROTO_LABELS = {"raw": "VISCA raw", "sony": "Sony 헤더"}
CHECK_SECONDS = 1.5

INQUIRIES = [bytes.fromhex("81090400FF"), bytes.fromhex("81090002FF")]  # CAM_PowerInq, CAM_VersionInq


def build_inquiry(body: bytes, proto: str, seq: int = 1) -> bytes:
    if proto == "sony":
        return b"\x01\x10" + struct.pack(">HI", len(body), seq) + body
    return body


def is_visca_reply(data: bytes, proto: str) -> bool:
    """정상 응답뿐 아니라 VISCA 오류 응답도 '말이 통한다'는 뜻이므로 인정한다"""
    if proto == "sony":
        # 0x0111 = VISCA 응답, 0x0201 = 제어 응답(순번 오류 등)
        return len(data) > 8 and data[:2] in (b"\x01\x11", b"\x02\x01")
    # y0 50 .. FF (응답) / y0 6x .. FF (오류), y = 카메라 주소 + 8. 보낸 패킷이 그대로 돌아온 것(0x81)은 제외
    return (len(data) >= 4 and data[0] & 0x8F == 0x80 and data[0] >= 0x90
            and data[1] >> 4 in (5, 6) and data[-1] == 0xFF)


def probe_visca(ip: str, candidates, seconds: float = CHECK_SECONDS):
    """답이 온 (port, proto) 목록을 candidates 순서대로 돌려준다"""
    socks = {}
    ok = set()
    try:
        for cand in candidates:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setblocking(False)
            socks[s] = cand
        end = time.time() + seconds
        for round_no in range(2):  # UDP 유실 대비 두 번
            for s, (port, proto) in socks.items():
                if (port, proto) in ok:
                    continue
                for i, body in enumerate(INQUIRIES):
                    try:
                        s.sendto(build_inquiry(body, proto, round_no * len(INQUIRIES) + i + 1), (ip, port))
                    except OSError:
                        pass
            until = end if round_no else end - seconds / 2
            while len(ok) < len(socks) and (left := until - time.time()) > 0:
                for s in select.select(list(socks), [], [], left)[0]:
                    try:
                        data, addr = s.recvfrom(2048)
                    except OSError:
                        continue
                    if addr[0] == ip and is_visca_reply(data, socks[s][1]):
                        ok.add(socks[s])
            if ok:
                break
    finally:
        for s in socks:
            s.close()
    return [c for c in candidates if c in ok]


def _web_open(ip: str) -> bool:
    try:
        with socket.create_connection((ip, 80), timeout=1.0):
            return True
    except OSError:
        return False


def check_camera(ip: str, port=None, proto=None, ping=None) -> dict:
    """현재 입력된 포트/방식을 먼저, 그 다음 흔한 조합을 확인한다. ping(ip) -> bool 은 서버가 넘겨준다"""
    ip = str(ip or "").strip()
    try:
        addr = ipaddress.IPv4Address(ip)
        if addr.is_multicast or addr.is_unspecified or addr == ipaddress.IPv4Address("255.255.255.255"):
            raise ValueError
    except ValueError:
        return {"ok": False, "ip": ip, "message": "카메라 IP 주소를 확인해 주세요."}

    candidates = list(CANDIDATES)
    try:
        current = (int(port), "sony" if proto == "sony" else "raw")
        if 0 < current[0] < 65536:
            candidates = [current] + [c for c in candidates if c != current]
    except (TypeError, ValueError):
        pass

    found = probe_visca(ip, candidates)
    if found:
        p, pr = found[0]
        return {"ok": True, "ip": ip, "port": p, "proto": pr,
                "message": f"카메라가 응답했어요 (UDP {p}, {PROTO_LABELS[pr]})."}

    if _web_open(ip) or (ping and ping(ip)):
        msg = ("네트워크에는 있지만 VISCA 응답이 없어요. 카메라 웹 설정에서 VISCA over IP 가 켜져 있는지와 "
               "포트 번호를 확인해 주세요. 응답을 보내지 않는 기종이면 UDP 1259, raw 로 저장한 뒤 직접 움직여 보세요.")
        return {"ok": False, "ip": ip, "reachable": True, "message": msg}

    nets = local_networks()
    if nets and not any(addr in net for _, net in nets):
        hub = ", ".join(i for i, _ in nets)
        msg = f"허브({hub})와 카메라({ip})의 네트워크 대역이 달라요. IP 앞 세 자리를 맞춰 주세요."
    else:
        msg = "카메라가 응답하지 않아요. 전원, 랜선, IP 주소를 확인해 주세요."
    return {"ok": False, "ip": ip, "reachable": False, "message": msg}
