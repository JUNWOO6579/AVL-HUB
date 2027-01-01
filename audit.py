"""
자연어(AI) 명령 기록.

공공기관 납품 시 "누가, 언제, 무슨 말을 했고, AI가 무엇으로 해석했고, 실제로 무엇을 실행했는지"를
남기기 위한 JSON Lines 로그. 웹 서버가 공개하는 폴더(BASE_DIR) 밖에 저장한다.

- 위치: AVL_AUDIT_DIR (기본 ~/.avl-hub/logs) / nl_audit.jsonl
- 크기가 AVL_AUDIT_MAX_BYTES(기본 5MB)를 넘으면 .1 ~ .5 로 돌려 쓴다.
- 기록 실패는 제어 동작을 막지 않는다(경고만 출력).
"""
import json
import os
import threading
import time

_LOCK = threading.Lock()
KEEP = 5


def _dir():
    return os.environ.get("AVL_AUDIT_DIR") or os.path.join(os.path.expanduser("~"), ".avl-hub", "logs")


def _max_bytes():
    try:
        return int(os.environ.get("AVL_AUDIT_MAX_BYTES", 5 * 1024 * 1024))
    except ValueError:
        return 5 * 1024 * 1024


def path():
    return os.path.join(_dir(), "nl_audit.jsonl")


def _rotate(p):
    for i in range(KEEP - 1, 0, -1):
        src, dst = f"{p}.{i}", f"{p}.{i + 1}"
        if os.path.exists(src):
            os.replace(src, dst)
    os.replace(p, f"{p}.1")


def record(event, **fields):
    """event: 'preview' | 'execute' | 'expired' 등. fields 는 JSON 으로 직렬화 가능한 값."""
    entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, **fields}
    line = json.dumps(entry, ensure_ascii=False)
    try:
        with _LOCK:
            os.makedirs(_dir(), mode=0o700, exist_ok=True)
            p = path()
            if os.path.exists(p) and os.path.getsize(p) + len(line) > _max_bytes():
                _rotate(p)
            with open(p, "a", encoding="utf-8") as f:
                f.write(line + "\n")
            os.chmod(p, 0o600)
    except OSError as e:
        print(f"[AUDIT] 기록 실패: {e}", flush=True)
