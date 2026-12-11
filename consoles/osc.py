"""
의존성 없는 최소 OSC 1.0 인코더/디코더 (WING, X32, XR, Generic OSC 공용).
python-osc 없이도 동작하도록 직접 구현.
"""
import struct
from typing import Any, List, Sequence, Tuple


def _pad(b: bytes) -> bytes:
    return b + b"\x00" * (4 - len(b) % 4)


def _pad_str(s: str) -> bytes:
    # OSC 문자열: NUL 종료 + 4바이트 정렬 (길이가 4의 배수여도 NUL 하나는 필수)
    return _pad(s.encode("utf-8"))


def encode(address: str, args: Sequence[Any] = ()) -> bytes:
    tags = ","
    payload = b""
    for a in args:
        if isinstance(a, bool):
            tags += "i"
            payload += struct.pack(">i", int(a))
        elif isinstance(a, int):
            tags += "i"
            payload += struct.pack(">i", a)
        elif isinstance(a, float):
            tags += "f"
            payload += struct.pack(">f", a)
        elif isinstance(a, (bytes, bytearray)):
            tags += "b"
            blob = bytes(a)
            payload += struct.pack(">i", len(blob)) + blob + b"\x00" * ((4 - len(blob) % 4) % 4)
        else:
            tags += "s"
            payload += _pad_str(str(a))
    return _pad_str(address) + _pad_str(tags) + payload


def _read_str(data: bytes, off: int) -> Tuple[str, int]:
    end = data.index(b"\x00", off)
    s = data[off:end].decode("utf-8", errors="replace")
    return s, (end + 4) & ~3


def decode(data: bytes) -> Tuple[str, List[Any]]:
    """단일 OSC 메시지 디코드. 번들(#bundle)은 decode_packet 사용."""
    try:
        addr, off = _read_str(data, 0)
        if off >= len(data) or data[off:off + 1] != b",":
            return addr, []
        tags, off = _read_str(data, off)
        vals: List[Any] = []
        for t in tags[1:]:
            if t == "i":
                vals.append(struct.unpack(">i", data[off:off + 4])[0]); off += 4
            elif t == "f":
                vals.append(struct.unpack(">f", data[off:off + 4])[0]); off += 4
            elif t == "s":
                s, off = _read_str(data, off); vals.append(s)
            elif t == "b":
                n = struct.unpack(">i", data[off:off + 4])[0]; off += 4
                vals.append(data[off:off + n]); off += (n + 3) & ~3
            elif t == "T":
                vals.append(True)
            elif t == "F":
                vals.append(False)
            elif t == "N":
                vals.append(None)
            else:
                break  # 모르는 타입이면 거기서 중단
        return addr, vals
    except (ValueError, struct.error, IndexError):
        return "", []


def decode_packet(data: bytes) -> List[Tuple[str, List[Any]]]:
    """메시지 또는 번들을 받아 (address, args) 목록으로 펼친다."""
    if data.startswith(b"#bundle\x00"):
        out = []
        off = 16  # "#bundle\0" + 8바이트 timetag
        while off + 4 <= len(data):
            n = struct.unpack(">i", data[off:off + 4])[0]
            off += 4
            out.extend(decode_packet(data[off:off + n]))
            off += n
        return out
    msg = decode(data)
    return [msg] if msg[0] else []
