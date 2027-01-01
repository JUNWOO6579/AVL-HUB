"""
장비 IP 자동 검색 (관리자 화면 > 하드웨어 설정 > 장비 찾기)

같은 네트워크에 있는 음향/영상/조명 장비를 찾아 IP 를 알려준다.
장비에 '제어' 명령은 절대 보내지 않고, 각 제조사가 공개한 '검색(누구 있어요?)' 질의만 보낸다.

  - Behringer WING        : UDP 2222 브로드캐스트 "WING?"
  - Behringer X32/M32/XR  : OSC /xinfo (UDP 10023, 10024)
  - Blackmagic / NDI 등   : mDNS(Bonjour) 서비스 질의
  - PTZ 카메라             : Sony VISCA-IP "ENQ:network"(UDP 52380), ONVIF WS-Discovery(UDP 3702)
  - 조명                   : Art-Net ArtPoll(UDP 6454), sACN 소스 수신(239.255.250.214)
  - 그 외                  : 같은 대역(/24) TCP 포트 확인 + ARP 표의 MAC 제조사

모든 검색은 동시에 몇 초 안에 끝나고, 실패한 방법은 조용히 건너뛴다.
"""
import ipaddress
import re
import select
import socket
import struct
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

SCAN_SECONDS = 3.0

# 종류(kind): mixer / switcher / ptz / lighting / recorder / streaming / video / unknown
KIND_LABELS = {
    "mixer": "Audio mixer",
    "switcher": "Video switcher",
    "ptz": "PTZ camera",
    "lighting": "Lighting",
    "recorder": "Recorder",
    "streaming": "Streaming",
    "video": "Video device",
    "unknown": "Unknown",
}


# ------------------------------------------------------------------------------
# 내 네트워크 정보
# ------------------------------------------------------------------------------
def local_networks():
    """[(내IP, IPv4Network)] — 루프백 제외. ip 명령이 없으면 기본 경로 IP 기준 /24 로 가정"""
    nets = []
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=2).stdout
        for m in re.finditer(r"inet (\d+\.\d+\.\d+\.\d+)/(\d+)", out):
            ip, prefix = m.group(1), int(m.group(2))
            if ip.startswith("127.") or ip.startswith("169.254."):
                continue
            nets.append((ip, ipaddress.ip_network(f"{ip}/{prefix}", strict=False)))
    except Exception:
        pass
    if not nets:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("10.255.255.255", 1))  # 실제 전송 없음
            ip = s.getsockname()[0]
            s.close()
            if not ip.startswith("127."):
                nets.append((ip, ipaddress.ip_network(f"{ip}/24", strict=False)))
        except Exception:
            pass
    return nets


def _broadcast_addrs(nets):
    addrs = {"255.255.255.255"}
    for _, net in nets:
        addrs.add(str(net.broadcast_address))
    return sorted(addrs)


def _scan_hosts(nets, own_ips):
    """포트 확인 대상. 대역이 /24 보다 크면 내 IP 주변 /24 만 본다 (너무 오래 걸리지 않게)"""
    hosts = []
    for ip, net in nets:
        if net.prefixlen < 24:
            net = ipaddress.ip_network(f"{ip}/24", strict=False)
        hosts.extend(str(h) for h in net.hosts() if str(h) not in own_ips)
    return list(dict.fromkeys(hosts))


def _udp_socket(port=0, broadcast=True):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if broadcast:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.bind(("", port))
    return s


def _collect(sock, seconds, handler):
    """seconds 동안 들어오는 UDP 응답을 handler(data, ip) 로 넘긴다"""
    end = time.time() + seconds
    while True:
        left = end - time.time()
        if left <= 0:
            break
        r, _, _ = select.select([sock], [], [], left)
        if not r:
            break
        try:
            data, addr = sock.recvfrom(65535)
        except OSError:
            break
        try:
            handler(data, addr[0])
        except Exception:
            pass


def _send_all(sock, payload, addrs, port):
    for a in addrs:
        try:
            sock.sendto(payload, (a, port))
        except OSError:
            pass


# ------------------------------------------------------------------------------
# Behringer WING
# ------------------------------------------------------------------------------
def parse_wing_reply(data: bytes):
    """'WING,192.168.1.20,PGM,ngc-full,S/N,3.0.5' -> dict"""
    text = data.decode("ascii", "ignore").strip("\x00\r\n ")
    if not text.startswith("WING,"):
        return None
    parts = text.split(",")
    return {
        "ip": parts[1] if len(parts) > 1 else "",
        "name": parts[2] if len(parts) > 2 else "",
        "model": parts[3] if len(parts) > 3 else "WING",
        "serial": parts[4] if len(parts) > 4 else "",
        "firmware": parts[5] if len(parts) > 5 else "",
    }


def discover_wing(addrs, seconds, add):
    s = _udp_socket()
    try:
        _send_all(s, b"WING?", addrs, 2222)

        def h(data, src):
            info = parse_wing_reply(data)
            if info:
                add(info["ip"] or src, kind="mixer", vendor="Behringer", model=f"WING ({info['model']})",
                    name=info["name"], via="WING discovery", port=2223, console_type="WING", brand="Behringer")
        _collect(s, seconds, h)
    finally:
        s.close()


# ------------------------------------------------------------------------------
# Behringer X32 / M32 / X Air (OSC /xinfo)
# ------------------------------------------------------------------------------
def _osc_strings(data: bytes):
    """아주 단순한 OSC 파서: 주소, 타입태그, 문자열 인자만"""
    def read_str(i):
        j = data.index(b"\x00", i)
        s = data[i:j].decode("utf-8", "ignore")
        i = j + 1
        while i % 4:
            i += 1
        return s, i
    addr, i = read_str(0)
    tags, i = read_str(i)
    args = []
    for t in tags.lstrip(","):
        if t == "s":
            v, i = read_str(i)
            args.append(v)
        elif t in "if":
            i += 4
    return addr, args


def parse_xinfo_reply(data: bytes):
    """/xinfo ,ssss  IP 이름 모델 펌웨어"""
    addr, args = _osc_strings(data)
    if addr != "/xinfo" or len(args) < 3:
        return None
    return {"ip": args[0], "name": args[1], "model": args[2], "firmware": args[3] if len(args) > 3 else ""}


def _xinfo_console_type(model: str, port: int):
    m = model.upper()
    if m.startswith("M32"):
        return "Midas", "M32"
    if m.startswith("X32"):
        return "Behringer", "X32"
    if m.startswith("MR"):
        return "Midas", "MR18"
    if m.startswith("XR") or port == 10024:
        return "Behringer", "XR18"
    return "Behringer", "X32"


def discover_xinfo(addrs, seconds, add):
    s = _udp_socket()
    try:
        msg = b"/xinfo\x00\x00"
        for port in (10023, 10024):
            _send_all(s, msg, addrs, port)

        def h(data, src):
            info = parse_xinfo_reply(data)
            if not info:
                return
            port = 10024 if info["model"].upper().startswith(("XR", "MR")) else 10023
            brand, ctype = _xinfo_console_type(info["model"], port)
            add(info["ip"] or src, kind="mixer", vendor=brand, model=info["model"], name=info["name"],
                via="OSC /xinfo", port=port, console_type=ctype, brand=brand)
        _collect(s, seconds, h)
    finally:
        s.close()


# ------------------------------------------------------------------------------
# mDNS / Bonjour (Blackmagic, NDI, 기타)
# ------------------------------------------------------------------------------
MDNS_SERVICES = {
    "_blackmagic._tcp.local": ("video", "Blackmagic"),
    "_switcher_ctrl._udp.local": ("switcher", "Blackmagic"),
    "_hyperdeck_ctrl._tcp.local": ("recorder", "Blackmagic"),
    "_videohub._tcp.local": ("video", "Blackmagic"),
    "_ndi._tcp.local": ("video", "NDI"),
    "_osc._udp.local": ("unknown", ""),
    "_rtsp._tcp.local": ("video", ""),
    "_http._tcp.local": ("unknown", ""),
}


def _dns_name(name: str) -> bytes:
    out = b""
    for label in name.strip(".").split("."):
        b = label.encode("utf-8")
        out += bytes([len(b)]) + b
    return out + b"\x00"


def build_mdns_query(services) -> bytes:
    qs = b"".join(_dns_name(s) + struct.pack(">HH", 12, 0x8001) for s in services)  # PTR, QU 비트
    return struct.pack(">HHHHHH", 0, 0, len(services), 0, 0, 0) + qs


def _read_name(data, i, depth=0):
    labels = []
    while True:
        if i >= len(data) or depth > 20:
            raise ValueError("bad name")
        n = data[i]
        if n == 0:
            i += 1
            break
        if n & 0xC0 == 0xC0:
            ptr = ((n & 0x3F) << 8) | data[i + 1]
            labels.append(_read_name(data, ptr, depth + 1)[0])
            i += 2
            break
        labels.append(data[i + 1:i + 1 + n].decode("utf-8", "ignore"))
        i += 1 + n
    return ".".join(l for l in labels if l), i


def parse_mdns(data: bytes):
    """응답 패킷 -> {'ptr': [(service, instance)], 'a': {host: ip}, 'srv': {instance: (host, port)}, 'txt': {instance: {k:v}}}"""
    out = {"ptr": [], "a": {}, "srv": {}, "txt": {}}
    _, flags, qd, an, ns, ar = struct.unpack(">HHHHHH", data[:12])
    if not flags & 0x8000:
        return out
    i = 12
    for _ in range(qd):
        _, i = _read_name(data, i)
        i += 4
    for _ in range(an + ns + ar):
        name, i = _read_name(data, i)
        rtype, _, _, rdlen = struct.unpack(">HHIH", data[i:i + 10])
        i += 10
        rd = data[i:i + rdlen]
        if rtype == 12:
            out["ptr"].append((name, _read_name(data, i)[0]))
        elif rtype == 1 and rdlen == 4:
            out["a"][name] = socket.inet_ntoa(rd)
        elif rtype == 33:
            port = struct.unpack(">H", rd[4:6])[0]
            out["srv"][name] = (_read_name(data, i + 6)[0], port)
        elif rtype == 16:
            kv, j = {}, 0
            while j < len(rd):
                ln = rd[j]
                item = rd[j + 1:j + 1 + ln].decode("utf-8", "ignore")
                j += 1 + ln
                if "=" in item:
                    k, v = item.split("=", 1)
                    kv[k.lower()] = v
            out["txt"][name] = kv
        i += rdlen
    return out


def _bmd_kind(txt: dict, service: str, default):
    cls = (txt.get("class") or "").lower()
    if "atem" in cls or "switcher" in service:
        return "switcher"
    if "hyperdeck" in cls or "hyperdeck" in service:
        return "recorder"
    if "stream" in cls or "webpresenter" in cls or "presenter" in cls:
        return "streaming"
    return default


def discover_mdns(seconds, add):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
    s.bind(("", 0))  # 5353 이 아닌 포트 -> 장비가 우리에게 직접(유니캐스트) 답함
    try:
        s.sendto(build_mdns_query(list(MDNS_SERVICES)), ("224.0.0.251", 5353))

        def h(data, src):
            rec = parse_mdns(data)
            for service, instance in rec["ptr"]:
                svc = service.lower()
                if svc not in MDNS_SERVICES:
                    continue
                kind, vendor = MDNS_SERVICES[svc]
                txt = rec["txt"].get(instance, {})
                host, port = rec["srv"].get(instance, ("", None))
                ip = rec["a"].get(host) or src
                label = instance[: -len(service) - 1] if instance.endswith(service) else instance
                if vendor == "Blackmagic":
                    kind = _bmd_kind(txt, svc, kind)
                model = txt.get("name") or txt.get("model") or txt.get("class") or ""
                # 일반 http/osc 서비스는 이름으로 장비를 짐작
                if not vendor:
                    low = label.lower()
                    if "blackmagic" in low or "atem" in low:
                        vendor, kind = "Blackmagic", ("switcher" if "atem" in low else "video")
                    elif "ptz" in low or "camera" in low:
                        kind = "ptz"
                add(ip, kind=kind, vendor=vendor, model=model, name=label, via=f"mDNS {svc.replace('.local', '')}",
                    port=port)
        _collect(s, seconds, h)
    finally:
        s.close()


# ------------------------------------------------------------------------------
# Sony VISCA-over-IP 설정 프로토콜 (UDP 52380, ENQ:network)
# ------------------------------------------------------------------------------
def parse_visca_enq(data: bytes):
    """\\x02MAC:..\\xffMODEL:..\\xffIPADR:..\\xff...\\x03 -> dict"""
    fields = {}
    for part in data.strip(b"\x02\x03\xff").split(b"\xff"):
        part = part.strip(b"\x02\x03")
        if b":" in part:
            k, v = part.split(b":", 1)
            fields[k.decode("ascii", "ignore").upper()] = v.decode("ascii", "ignore")
    return fields if ("IPADR" in fields or "MAC" in fields) else None


def discover_visca(addrs, seconds, add):
    s = _udp_socket()
    try:
        _send_all(s, b"\x02ENQ:network\xff\x03", addrs, 52380)

        def h(data, src):
            f = parse_visca_enq(data)
            if f:
                add(f.get("IPADR") or src, kind="ptz", vendor="Sony 호환 (VISCA-IP)", model=f.get("MODEL", ""),
                    name=f.get("NAME", ""), via="VISCA-IP 검색", port=52381, mac=f.get("MAC", ""))
        _collect(s, seconds, h)
    finally:
        s.close()


# ------------------------------------------------------------------------------
# ONVIF WS-Discovery (IP/PTZ 카메라)
# ------------------------------------------------------------------------------
WSD_PROBE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
    'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
    'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
    'xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
    '<e:Header><w:MessageID>uuid:{mid}</w:MessageID>'
    '<w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
    '<w:Action e:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>'
    '</e:Header><e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>'
)


def parse_wsd(data: bytes):
    from urllib.parse import unquote, urlparse
    text = data.decode("utf-8", "ignore")
    if "ProbeMatch" not in text:
        return None
    xaddrs = re.search(r"<[^>]*XAddrs>([^<]+)<", text)
    scopes = re.search(r"<[^>]*Scopes[^>]*>([^<]+)<", text)
    info = {"ip": "", "name": "", "model": "", "vendor": ""}
    if xaddrs:
        for url in xaddrs.group(1).split():
            host = urlparse(url).hostname or ""
            if re.match(r"^\d+\.\d+\.\d+\.\d+$", host):
                info["ip"] = host
                break
    if scopes:
        for sc in scopes.group(1).split():
            m = re.search(r"onvif://www\.onvif\.org/(name|hardware|mfr|manufacturer)/(.+)", sc, re.I)
            if m:
                key = {"name": "name", "hardware": "model"}.get(m.group(1).lower(), "vendor")
                info[key] = unquote(m.group(2))
    return info


def discover_onvif(seconds, add):
    s = _udp_socket(broadcast=False)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 4)
    try:
        s.sendto(WSD_PROBE.format(mid=uuid.uuid4()).encode(), ("239.255.255.250", 3702))

        def h(data, src):
            info = parse_wsd(data)
            if info:
                add(info["ip"] or src, kind="ptz", vendor=info["vendor"], model=info["model"], name=info["name"],
                    via="ONVIF 검색")
        _collect(s, seconds, h)
    finally:
        s.close()


# ------------------------------------------------------------------------------
# Art-Net ArtPoll (조명 노드/콘솔)
# ------------------------------------------------------------------------------
ARTPOLL = b"Art-Net\x00" + struct.pack("<H", 0x2000) + struct.pack(">H", 14) + b"\x00\x00"


def parse_artpoll_reply(data: bytes):
    if len(data) < 108 or not data.startswith(b"Art-Net\x00") or struct.unpack("<H", data[8:10])[0] != 0x2100:
        return None
    return {
        "ip": socket.inet_ntoa(data[10:14]),
        "short": data[26:44].split(b"\x00")[0].decode("latin-1", "ignore"),
        "long": data[44:108].split(b"\x00")[0].decode("latin-1", "ignore"),
    }


def discover_artnet(addrs, seconds, add, own_ips):
    try:
        s = _udp_socket(6454)  # 응답이 6454 로 오기 때문에 같은 포트에서 받는다
    except OSError:
        s = _udp_socket()
    try:
        # 내 대역 브로드캐스트 + Art-Net 표준 대역(2.x / 10.x)
        _send_all(s, ARTPOLL, list(addrs) + ["2.255.255.255", "10.255.255.255"], 6454)

        def h(data, src):
            info = parse_artpoll_reply(data)
            if info and src not in own_ips:
                add(src, kind="lighting", vendor="Art-Net", model=info["long"], name=info["short"], via="Art-Net 검색",
                    port=6454)
        _collect(s, seconds, h)
    finally:
        s.close()


# ------------------------------------------------------------------------------
# sACN (E1.31) — 지금 sACN 을 내보내고 있는 콘솔을 '듣기만' 한다
# ------------------------------------------------------------------------------
def parse_sacn(data: bytes):
    if len(data) < 108 or data[4:16] != b"ASC-E1.17\x00\x00\x00":
        return None
    return {"name": data[44:108].split(b"\x00")[0].decode("utf-8", "ignore")}


def discover_sacn(seconds, add, own_ips):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("", 5568))
        groups = ["239.255.250.214"] + [f"239.255.0.{u}" for u in range(1, 5)]  # 유니버스 검색 + 1~4
        for g in groups:
            try:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                             struct.pack("4s4s", socket.inet_aton(g), socket.inet_aton("0.0.0.0")))
            except OSError:
                pass

        def h(data, src):
            info = parse_sacn(data)
            if info and src not in own_ips:
                add(src, kind="lighting", vendor="sACN", name=info["name"], via="sACN 수신")
        _collect(s, seconds, h)
    except OSError:
        pass
    finally:
        s.close()


# ------------------------------------------------------------------------------
# 일반 검색: TCP 포트 확인 (연결 후 바로 닫음, 명령 전송 없음)
# ------------------------------------------------------------------------------
PORT_HINTS = {
    49280: ("mixer", "Yamaha", "Yamaha 콘솔 (RCP)", {"brand": "Yamaha", "console_type": "DM3"}),
    51325: ("mixer", "Allen & Heath", "A&H 콘솔", {"brand": "AllenHeath", "console_type": "SQ"}),
    51326: ("mixer", "Allen & Heath", "A&H 콘솔", {"brand": "AllenHeath", "console_type": "SQ"}),
    9993: ("recorder", "Blackmagic", "HyperDeck", {}),
    9990: ("video", "Blackmagic", "Videohub", {}),
    5678: ("ptz", "PTZOptics 호환", "VISCA TCP", {}),
    554: ("video", "", "RTSP 영상 (카메라 가능성)", {"weak": True}),
    8099: ("switcher", "vMix", "vMix", {}),
    80: ("unknown", "", "웹 관리 페이지", {}),
}


def _probe(ip, port, timeout=0.5):
    try:
        with socket.create_connection((ip, port), timeout=timeout) as c:
            banner = ""
            if port == 9993:  # HyperDeck 는 접속하면 스스로 기종 정보를 보낸다 (읽기만)
                c.settimeout(0.5)
                try:
                    banner = c.recv(512).decode("ascii", "ignore")
                except OSError:
                    pass
            return True, banner
    except OSError:
        return False, ""


def _http_title(ip):
    try:
        with socket.create_connection((ip, 80), timeout=0.8) as c:
            c.settimeout(0.8)
            c.sendall(f"GET / HTTP/1.0\r\nHost: {ip}\r\n\r\n".encode())
            buf = b""
            while len(buf) < 8192:
                chunk = c.recv(2048)
                if not chunk:
                    break
                buf += chunk
        text = buf.decode("utf-8", "ignore")
        m = re.search(r"<title[^>]*>([^<]{1,80})</title>", text, re.I)
        server = re.search(r"^Server:\s*(.+)$", text, re.I | re.M)
        return (m.group(1).strip() if m else "") or (server.group(1).strip() if server else "")
    except OSError:
        return ""


def _guess_from_title(title):
    t = title.lower()
    rules = [
        ("soundcraft", ("mixer", "Soundcraft", {"brand": "Soundcraft", "console_type": "Ui"})),
        ("ui24", ("mixer", "Soundcraft", {"brand": "Soundcraft", "console_type": "Ui"})),
        ("blackmagic", ("video", "Blackmagic", {})),
        ("ptzoptics", ("ptz", "PTZOptics", {})),
        ("ptz", ("ptz", "", {})),
        ("camera", ("ptz", "", {})),
        ("ipc", ("ptz", "", {})),
        ("grandma", ("lighting", "MA Lighting", {})),
        ("artnet", ("lighting", "", {})),
        ("art-net", ("lighting", "", {})),
        ("dmx", ("lighting", "", {})),
        ("vmix", ("switcher", "vMix", {})),
        ("avmatrix", ("switcher", "AVMatrix", {})),
        ("roland", ("switcher", "Roland", {})),
    ]
    for key, val in rules:
        if key in t:
            return val
    return None


def _mass_connect(pairs, timeout=0.8, chunk=400):
    """(ip, port) 여러 개를 한꺼번에 TCP 연결 시도 -> 열린 것만 반환 (연결 즉시 닫음)"""
    import errno
    open_pairs = []
    for k in range(0, len(pairs), chunk):
        socks = {}
        for ip, port in pairs[k:k + chunk]:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setblocking(False)
            rc = s.connect_ex((ip, port))
            if rc in (0, errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY):
                socks[s] = (ip, port)
            else:
                s.close()
        end = time.time() + timeout
        pending = set(socks)
        while pending:
            left = end - time.time()
            if left <= 0:
                break
            _, w, _ = select.select([], list(pending), [], left)
            if not w:
                break
            for s in w:
                pending.discard(s)
                if s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                    open_pairs.append(socks[s])
        for s in socks:
            s.close()
    return open_pairs


def discover_ports(hosts, add, stop_at):
    pairs = [(ip, port) for ip in hosts for port in PORT_HINTS]
    found = {}
    for ip, port in _mass_connect(pairs):
        found.setdefault(ip, []).append(port)

    def detail(item):
        ip, ports = item
        out = []
        for port in ports:
            if port == 80:
                continue
            kind, vendor, model, extra = PORT_HINTS[port]
            if port == 9993:
                _, banner = _probe(ip, port)
                m = re.search(r"model:\s*(.+)", banner, re.I)
                if m:
                    model = m.group(1).strip()
            out.append(dict(kind=kind, vendor=vendor, model=model, via=f"TCP {port} 열림", port=port, **extra))
        if 80 in ports:
            title = _http_title(ip) if time.time() < stop_at else ""
            guess = _guess_from_title(title) if title else None
            if guess:
                kind, vendor, extra = guess
                out.append(dict(kind=kind, vendor=vendor, name=title, via="웹 페이지 제목", **extra))
            else:
                out.append(dict(kind="unknown", name=title, via="웹 페이지 있음 (TCP 80)", weak=True))
        return ip, out

    with ThreadPoolExecutor(max_workers=32) as ex:
        for ip, items in ex.map(detail, found.items()):
            for it in items:
                add(ip, **it)


# ------------------------------------------------------------------------------
# ARP 표 + MAC 제조사 (참고용)
# ------------------------------------------------------------------------------
OUI_VENDORS = {
    "7C:2E:0D": ("Blackmagic", "video"),
    "00:A0:DE": ("Yamaha", "mixer"),
    "00:04:C4": ("Allen & Heath", "mixer"),
    "B8:27:EB": ("Raspberry Pi", "unknown"),
    "DC:A6:32": ("Raspberry Pi", "unknown"),
    "E4:5F:01": ("Raspberry Pi", "unknown"),
    "D8:3A:DD": ("Raspberry Pi", "unknown"),
    "2C:CF:67": ("Raspberry Pi", "unknown"),
}


def read_arp():
    """{ip: mac}"""
    table = {}
    try:
        with open("/proc/net/arp") as f:
            next(f)
            for line in f:
                cols = line.split()
                if len(cols) >= 4 and cols[3] != "00:00:00:00:00:00":
                    table[cols[0]] = cols[3].upper()
    except OSError:
        pass
    return table


# ------------------------------------------------------------------------------
# 전체 검색
# ------------------------------------------------------------------------------
_scan_lock = threading.Lock()


def scan(seconds: float = SCAN_SECONDS, port_scan: bool = True):
    """같은 네트워크의 장비를 찾아 목록으로 돌려준다. 동시에 한 번만 실행."""
    if not _scan_lock.acquire(blocking=False):
        return {"ok": False, "error": "이미 검색 중이에요. 잠시 후 다시 시도해 주세요.", "devices": []}
    try:
        return _scan(seconds, port_scan)
    finally:
        _scan_lock.release()


def _scan(seconds, port_scan):
    started = time.time()
    nets = local_networks()
    own_ips = {ip for ip, _ in nets}
    addrs = _broadcast_addrs(nets)
    devices = {}
    lock = threading.Lock()

    def add(ip, kind="unknown", vendor="", model="", name="", via="", port=None, weak=False, **extra):
        if not ip or ip in own_ips or ip.startswith("0.") or ip == "255.255.255.255":
            return
        with lock:
            d = devices.setdefault(ip, {"ip": ip, "kind": "unknown", "vendor": "", "model": "", "name": "",
                                        "via": [], "ports": [], "weak": True})
            # 확실한 정보(제조사 검색 응답)가 '짐작'보다 우선
            if not weak and (d["weak"] or d["kind"] == "unknown"):
                if kind != "unknown" or d["kind"] == "unknown":
                    d["kind"] = kind
                d["weak"] = False
            elif d["kind"] == "unknown" and kind != "unknown":
                d["kind"] = kind
            for k, v in (("vendor", vendor), ("model", model), ("name", name)):
                if v and not d[k]:
                    d[k] = v
            if via and via not in d["via"]:
                d["via"].append(via)
            if port and port not in d["ports"]:
                d["ports"].append(port)
            for k, v in extra.items():
                if v and not d.get(k):
                    d[k] = v

    jobs = [
        lambda: discover_wing(addrs, seconds, add),
        lambda: discover_xinfo(addrs, seconds, add),
        lambda: discover_mdns(seconds, add),
        lambda: discover_visca(addrs, seconds, add),
        lambda: discover_onvif(seconds, add),
        lambda: discover_artnet(addrs, seconds, add, own_ips),
        lambda: discover_sacn(seconds, add, own_ips),
    ]
    if port_scan and nets:
        hosts = _scan_hosts(nets, own_ips)
        jobs.append(lambda: discover_ports(hosts, add, started + seconds + 3))

    errors = []

    def run(fn):
        try:
            fn()
        except Exception as e:
            errors.append(str(e))

    threads = [threading.Thread(target=run, args=(j,), daemon=True) for j in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=seconds + 10)

    arp = read_arp()
    for ip, d in devices.items():
        mac = arp.get(ip) or d.get("mac", "")
        if mac:
            d["mac"] = mac.upper()
            hit = OUI_VENDORS.get(mac.upper()[:8])
            if hit:
                if not d["vendor"]:
                    d["vendor"] = hit[0]
                if d["kind"] == "unknown":
                    d["kind"] = hit[1]
        d["kind_label"] = KIND_LABELS.get(d["kind"], d["kind"])
        d["via"] = ", ".join(d["via"])

    order = list(KIND_LABELS)
    result = sorted(devices.values(), key=lambda d: (order.index(d["kind"]) if d["kind"] in order else 99,
                                                     tuple(int(x) for x in d["ip"].split("."))))
    return {
        "ok": True,
        "devices": result,
        "networks": [f"{ip} ({net})" for ip, net in nets],
        "seconds": round(time.time() - started, 1),
        "errors": errors,
    }


if __name__ == "__main__":
    import json
    print(json.dumps(scan(), ensure_ascii=False, indent=2))
