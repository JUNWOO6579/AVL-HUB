import asyncio
import json
import socket
import http.server
import socketserver
import threading
import os
import shutil
import websockets
import datetime
import hmac
import time
import uuid
from urllib.parse import urlparse, parse_qs, unquote

# 1초마다 요일/시각을 검사해 등록된 매크로를 실행하는 워커 루프
last_executed_minute = None

async def scheduler_loop():
    global last_executed_minute
    while True:
        try:
            now = datetime.datetime.now()
            current_day = (now.weekday() + 1) % 7 # 파이썬(월:0~일:6) -> JS(일:0~토:6) 변환
            current_time = now.strftime("%H:%M")

            # 동일 분 내 중복 실행 방지
            if current_time != last_executed_minute:
                hub_data = load_hub_data()
                schedules = hub_data.get("schedules", [])
                macros = hub_data.get("macros", [])

                for item in schedules:
                    if item.get("enabled", True):
                        if current_day in item.get("days", []) and item.get("time") == current_time:
                            macro_idx = item.get("macro_idx")
                            if 0 <= macro_idx < len(macros):
                                target_macro = macros[macro_idx]
                                print(f"[스케줄 자동 실행] {item.get('name')} -> {target_macro.get('name')}", flush=True)
                                asyncio.create_task(execute_macro_step(target_macro, macro_idx))
                
                last_executed_minute = current_time
        except Exception as e:
            print(f"[Scheduler Error] {e}", flush=True)

        await asyncio.sleep(1)

# 모듈화된 콘솔 팩토리, PTZ 컨트롤러 및 비디오 스위처 드라이버
import accounts
from consoles import create_console_driver, CONSOLE_REGISTRY, VERIFIED_CONSOLES
from consoles.generic import NotConfiguredConsole
from mixer_api import handle_mixer_message
from ptz import PTZController
from ptz_detail import PTZDetail
from video_switcher import create_switcher_driver, SUPPORTED_SWITCHERS
import nlu
import discovery
import audit
import ptz_check

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MACRO_FILE = os.path.join(BASE_DIR, "hub_config.json")
# 저장소에는 예시만 두고, 현장 설정(hub_config.json)은 git 에 올리지 않는다 (.gitignore)
EXAMPLE_FILE = os.path.join(BASE_DIR, "hub_config.example.json")

DEFAULT_DATA = {
    "switcher": {
        "model": "atem_mini",
        "ip": "",
        "enabled": True
    },
    "macros": [
        {"name": "All On", "desc": "Power sequencer ALL ON / mixer ready", "power": 1, "snap": 1, "unmutes": ["ch/1"], "ptz_cam": 1, "ptz": 1},
        {"name": "Speech", "desc": "Presenter mic on / tight shot", "snap": 2, "unmutes": ["ch/1"], "mutes": ["ch/2", "ch/3"], "ptz_cam": 1, "ptz": 2, "switcher": 2},
        {"name": "Band", "desc": "Instruments on / wide shot", "snap": 3, "unmutes": ["ch/1", "ch/2", "ch/3", "ch/4"], "ptz_cam": 2, "ptz": 3, "switcher": 1},
        {"name": "Break", "desc": "Soft lights / BGM only", "snap": 1, "unmutes": ["ch/5"], "mutes": ["ch/1"], "ptz_cam": 1, "ptz": 4},
        {"name": "Video", "desc": "PC audio on / switcher to slides", "snap": 1, "unmutes": ["aux/1", "aux/2"], "switcher": 4},
        {"name": "All Off", "desc": "All mute / power sequencer OFF", "power": 0, "snap": 1, "mutes": ["ch/1", "ch/2"]}
    ],
    "deck_pages": [
        [
            {"title": "All On", "icon": "⚡", "macro_idx": 0},
            {"title": "Speech", "icon": "🎙️", "macro_idx": 1},
            {"title": "Band", "icon": "🎸", "macro_idx": 2},
            {"title": "Break", "icon": "🎵", "macro_idx": 3},
            {"title": "Video", "icon": "🎬", "macro_idx": 4}
        ]
    ],
    "schedules": [
        {"name": "Every day 9 AM", "enabled": True, "days": [0, 1, 2, 3, 4, 5, 6], "time": "09:00", "macro_idx": 0},
        {"name": "Every day 6 PM", "enabled": True, "days": [0, 1, 2, 3, 4, 5, 6], "time": "18:00", "macro_idx": 5}
    ]
}

def _ensure_hub_config():
    """처음 실행이면 예시 설정을 현장 설정 파일로 복사한다."""
    if not os.path.exists(MACRO_FILE) and os.path.exists(EXAMPLE_FILE):
        try:
            shutil.copyfile(EXAMPLE_FILE, MACRO_FILE)
            print(f"[*] 예시 설정으로 {MACRO_FILE} 생성", flush=True)
        except OSError as e:
            print(f"[CONFIG INIT ERR] {e}", flush=True)


def load_hub_data():
    _ensure_hub_config()
    if os.path.exists(MACRO_FILE):
        try:
            with open(MACRO_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
                if "macros" in d:
                    if "deck_pages" not in d and "deck_layout" in d:
                        d["deck_pages"] = [d["deck_layout"][:5]]
                    return d
        except Exception as e:
            print(f"[LOAD ERR] {e}", flush=True)
    return DEFAULT_DATA

def save_hub_data(data):
    try:
        with open(MACRO_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"[파일 저장 성공] {MACRO_FILE} 에 기록 완료", flush=True)
    except Exception as e:
        print(f"[SAVE ERR] {e}", flush=True)

# ==============================================================================
# 1. 통합 네트워크 설정
# ==============================================================================
# 장비 IP 는 현장마다 다르므로 기본값을 비워 둔다. 하드웨어 설정 > 장비 찾기(자동 검색)나
# 직접 입력으로 채우면 hub_config.json 에 저장된다. 비어 있는 장비에는 명령을 보내지 않는다
NO_IP_MSG = "하드웨어 설정 > 장비 찾기에서 IP 를 입력하세요."

CONFIG = {
    "AUDIO_TYPE": "WING",
    "AUDIO_IP": "",
    "AUDIO_PORT": 2223,

    "SWITCHER_MODEL": "atem_mini",
    "SWITCHER_IP": "",

    "LIGHT_IP": "",
    "LIGHT_PORT": 8000,

    "PTZ_MODE": "IP",
    "PTZ_SERIAL_PORT": "/dev/ttyUSB0",
    "PTZ_BAUDRATE": 9600,
    "PTZ_CAMERAS": {
        "1": {"ip": "", "port": 52381},
        "2": {"ip": "", "port": 52381},
        "3": {"ip": "", "port": 52381},
        "4": {"ip": "", "port": 52381}
    },

    "POWER_IP": "",
    "POWER_PORT": 4001,
    "HTTP_PORT": 8080,
    "WS_PORT": 8765,

    # 자연어 명령용 로컬 LLM (비워 두면 규칙 매칭만 사용)
    # 예) Ollama: AVL_LLM_URL=http://192.168.219.50:11434
    #     llama.cpp llama-server: AVL_LLM_URL=http://192.168.219.50:8081 AVL_LLM_API=openai
    "LLM_URL": os.environ.get("AVL_LLM_URL", ""),
    "LLM_API": os.environ.get("AVL_LLM_API", "ollama"),
    # TX-C(N100 8GB) 기준 3~4B 모델 권장. 공공기관 납품은 출처가 분명한 모델(docs/LLM.md)
    "LLM_MODEL": os.environ.get("AVL_LLM_MODEL", "qwen3:4b"),
    "LLM_THINK": os.environ.get("AVL_LLM_THINK", ""),
    "LLM_KEEP_ALIVE": os.environ.get("AVL_LLM_KEEP_ALIVE", "-1"),
    "LLM_TIMEOUT": 30
}

# ==============================================================================
# 2. 드라이버 인스턴스 및 상태 브로드캐스트
# ==============================================================================
active_driver = None
active_switcher = None
connected_clients = set()
aux_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
ptz_ctrl = PTZController(CONFIG["PTZ_MODE"], CONFIG["PTZ_SERIAL_PORT"], CONFIG["PTZ_BAUDRATE"])
ptz_detail = PTZDetail(ptz_ctrl)

async def broadcast(*args, **kwargs):
    if not connected_clients:
        return
    message = args[0] if args else kwargs.get("message", {})
    payload = json.dumps(message)
    for ws in list(connected_clients):
        try:
            await ws.send(payload)
        except Exception:
            connected_clients.discard(ws)

def sync_broadcast(*args, **kwargs):
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(broadcast(*args, **kwargs))
    except RuntimeError:
        pass

def init_audio_driver(console_type: str, ip: str, port: int = None):
    global active_driver
    if active_driver and hasattr(active_driver, "stop"):
        try:
            active_driver.stop()
        except Exception:
            pass

    CONFIG["AUDIO_TYPE"] = console_type
    CONFIG["AUDIO_IP"] = ip
    if port:
        CONFIG["AUDIO_PORT"] = port

    # 콘솔별 추가 설정(스냅샷 이름, MIDI 채널, Generic OSC 주소 등)은 hub_config.json 의 console_options
    options = load_hub_data().get("console_options", {}).get(console_type, {})
    if not ip:
        active_driver = NotConfiguredConsole(ip, CONFIG["AUDIO_PORT"], None, options, reason=f"콘솔 IP 미설정. {NO_IP_MSG}")
    else:
        active_driver = create_console_driver(console_type, ip, CONFIG["AUDIO_PORT"], options)
    active_driver.bind_broadcast(sync_broadcast)
    print(f"[*] 오디오 드라이버 준비 완료: {console_type} ({ip}:{CONFIG['AUDIO_PORT']})", flush=True)

def init_switcher_driver(model: str, ip: str):
    global active_switcher
    if active_switcher:
        try:
            active_switcher.disconnect()
        except Exception:
            pass
    if not ip:
        active_switcher = None
        CONFIG["SWITCHER_MODEL"] = model
        CONFIG["SWITCHER_IP"] = ""
        print(f"[*] 비디오 스위처 IP 미설정. {NO_IP_MSG}", flush=True)
        return False
    try:
        active_switcher = create_switcher_driver(model)
        connected = active_switcher.connect(ip)
        CONFIG["SWITCHER_MODEL"] = model
        CONFIG["SWITCHER_IP"] = ip
        print(f"[*] 비디오 스위처 연결: {model} ({ip}) -> 연결상태: {connected}", flush=True)
        return connected
    except Exception as e:
        print(f"[SWITCHER INIT ERR] {e}", flush=True)
        return False

# ==============================================================================
# 3. 비디오 스위처, 조명, 전원 제어
# ==============================================================================
def send_switcher_cut(channel: int):
    global active_switcher
    if not active_switcher or not active_switcher.is_connected():
        init_switcher_driver(CONFIG["SWITCHER_MODEL"], CONFIG["SWITCHER_IP"])

    if active_switcher and active_switcher.is_connected():
        success = active_switcher.set_program(channel)
        if success:
            HUB_STATE["switcher_pgm"] = int(channel)
        print(f"[SWITCHER] CAM {channel}번 CUT 전환 완료 (성공: {success})", flush=True)
        return bool(success)
    print(f"[SWITCHER ERR] 스위처 통신 불가 (IP: {CONFIG['SWITCHER_IP']})", flush=True)
    return False

def send_lighting_cue(cue_num: float):
    cue_str = f"Goto Cue {float(cue_num):g}"
    if not CONFIG.get("LIGHT_IP"):
        print(f"[LIGHT] 조명 IP 미설정. {NO_IP_MSG}", flush=True)
        return
    addr = b"/cmd\x00" + b",s\x00\x00" + cue_str.encode("ascii") + b"\x00"
    while len(addr) % 4 != 0:
        addr += b"\x00"
    try:
        aux_sock.sendto(addr, (CONFIG["LIGHT_IP"], CONFIG["LIGHT_PORT"]))
    except Exception as e:
        print(f"[LIGHT ERR] {e}", flush=True)

def send_power_relay(channel: int, state: int):
    if not CONFIG.get("POWER_IP"):
        print(f"[POWER] 전원 장치 IP 미설정. {NO_IP_MSG}", flush=True)
        return
    cmd = f"RELAY,{channel},{state}\r\n".encode("ascii")
    try:
        aux_sock.sendto(cmd, (CONFIG["POWER_IP"], CONFIG["POWER_PORT"]))
    except Exception as e:
        print(f"[POWER ERR] {e}", flush=True)

# ==============================================================================
# 4. 통합 원클릭 매크로 시퀀서
# ==============================================================================
async def execute_macro_step(macro_data: dict, macro_idx=None):
    name = macro_data.get("name", "Scene")
    await broadcast({"type": "macro_state", "macro_idx": macro_idx, "name": name, "state": "running"})

    snap = macro_data.get("snap")
    unmutes = macro_data.get("unmutes", []) or []
    mutes = macro_data.get("mutes", []) or []
    ptz_cam = macro_data.get("ptz_cam", 1) or 1
    ptz_preset = macro_data.get("ptz", macro_data.get("ptz_preset"))
    switcher = macro_data.get("switcher")
    lighting = macro_data.get("lighting")
    power = macro_data.get("power")
    errors = []

    def step(label, fn):
        try:
            fn()
        except Exception as e:
            errors.append(f"{label}: {e}")
            print(f"[MACRO ERR] {label}: {e}", flush=True)

    if power is not None:
        step("Power", lambda: send_power_relay(0, int(power)))

    if active_driver and snap is not None:
        try:
            await asyncio.to_thread(active_driver.handle_recall, "direct", int(snap))
        except Exception as e:
            errors.append(f"Snapshot: {e}")
            print(f"[MACRO ERR] 스냅샷: {e}", flush=True)
        await asyncio.sleep(0.25)

    if active_driver:
        for ch in unmutes:
            step(f"Unmute {ch}", lambda ch=ch: active_driver.handle_mute(str(ch), 0))
        for ch in mutes:
            step(f"Mute {ch}", lambda ch=ch: active_driver.handle_mute(str(ch), 1))

    if ptz_preset is not None:
        step("PTZ", lambda: ptz_ctrl.send_preset(int(ptz_cam), int(ptz_preset), CONFIG["PTZ_CAMERAS"]))

    if switcher is not None:
        if not await asyncio.to_thread(send_switcher_cut, int(switcher)):
            errors.append("Switcher: no connection")

    if lighting is not None:
        step("Lighting", lambda: send_lighting_cue(float(lighting)))
        HUB_STATE["light_cue"] = float(lighting)

    HUB_STATE["active_macro_idx"] = macro_idx
    HUB_STATE["active_macro_name"] = name
    state = "error" if errors else "done"
    await broadcast({"type": "macro_state", "macro_idx": macro_idx, "name": name, "state": state, "errors": errors})
    await broadcast({"type": "system", "level": "error" if errors else "info",
                     "log": (f"✖ Preset partly failed: {name} ({'; '.join(errors)})" if errors else f"✔ Preset done: {name}")})
    await broadcast_status()

# ==============================================================================
# 4-1. 실시간 장비 상태 (터치 패널 / 관리자 상태바용)
# ==============================================================================
import subprocess
import time

HUB_STATE = {"active_macro_idx": None, "active_macro_name": None}
_reach_cache = {}  # ip -> bool (ping 결과)

def _ping(ip: str):
    """True=응답, False=무응답, None=확인 불가(ping 명령 없음)"""
    try:
        r = subprocess.run(["ping", "-c", "1", "-W", "1", ip], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        return r.returncode == 0
    except FileNotFoundError:
        return None
    except Exception:
        return False

async def reachability_loop():
    """UDP 전용 장비(조명/전원/PTZ)는 응답이 없으므로 10초마다 ping 으로 도달 여부만 확인"""
    loop = asyncio.get_running_loop()
    while True:
        targets = {CONFIG.get("LIGHT_IP"), CONFIG.get("POWER_IP"), CONFIG.get("AUDIO_IP")}
        for cam in (CONFIG.get("PTZ_CAMERAS") or {}).values():
            if isinstance(cam, dict) and cam.get("ip"):
                targets.add(cam["ip"])
        for ip in [t for t in targets if t]:
            _reach_cache[ip] = await loop.run_in_executor(None, _ping, ip)
        await asyncio.sleep(10)

def _switcher_inputs():
    """ATEM 이면 실제 PGM/PVW 입력 번호를 읽어 온다 (PKC3500/하드웨어 패널에서 바꿔도 반영)"""
    get = getattr(active_switcher, "get_inputs", None)
    if get is None or not active_switcher.is_connected():
        return None, None
    try:
        return get()
    except Exception:
        return None, None

def build_status():
    sw_ok = bool(active_switcher and active_switcher.is_connected())
    pgm, pvw = _switcher_inputs()
    if pgm is not None:
        HUB_STATE["switcher_pgm"] = pgm

    console_ok = None
    if active_driver is not None:
        # 믹서 드라이버 공통 베이스가 수신/keepalive 로 connected 를 관리한다
        drv_conn = getattr(active_driver, "connected", None)
        if isinstance(drv_conn, bool):
            console_ok = drv_conn
        else:
            console_ok = _reach_cache.get(CONFIG.get("AUDIO_IP"))

    cams = {}
    for k, cam in (CONFIG.get("PTZ_CAMERAS") or {}).items():
        if isinstance(cam, dict):
            cams[k] = _reach_cache.get(cam.get("ip"))

    return {
        "type": "device_status",
        "time": datetime.datetime.now().strftime("%H:%M:%S"),
        "clients": len(connected_clients),
        "active_macro_idx": HUB_STATE.get("active_macro_idx"),
        "active_macro_name": HUB_STATE.get("active_macro_name"),
        "devices": {
            "console":  {"label": CONFIG.get("AUDIO_TYPE", "Console"), "ok": console_ok, "ip": CONFIG.get("AUDIO_IP")},
            "switcher": {"label": CONFIG.get("SWITCHER_MODEL", "Switcher"), "ok": sw_ok, "ip": CONFIG.get("SWITCHER_IP"),
                         "pgm": HUB_STATE.get("switcher_pgm"), "pvw": pvw},
            "ptz":      {"label": f"PTZ ×{len(cams)}", "ok": (all(v for v in cams.values()) if cams and all(v is not None for v in cams.values()) else None), "cams": cams},
            "light":    {"label": "Lighting", "ok": _reach_cache.get(CONFIG.get("LIGHT_IP")), "ip": CONFIG.get("LIGHT_IP"), "cue": HUB_STATE.get("light_cue")},
            "power":    {"label": "Power", "ok": _reach_cache.get(CONFIG.get("POWER_IP")), "ip": CONFIG.get("POWER_IP")},
        },
    }

async def broadcast_status():
    await broadcast(build_status())

async def status_loop():
    while True:
        try:
            await _drop_unauthorized()
            await broadcast_status()
        except Exception as e:
            print(f"[STATUS ERR] {e}", flush=True)
        await asyncio.sleep(2)

# ==============================================================================
# 4-2. 카메라 / 스위처 세부 설정
# ==============================================================================
_switcher_watchers = set()  # 스위처 세부 설정 화면을 열어 둔 접속
_reply_tasks = set()

def _reply_later(websocket, fn, *args):
    """응답을 기다리는 장비 명령을 뒤에서 실행한다. 그동안에도 같은 화면의 PTZ 정지 명령이 바로 나가야 한다"""
    async def run():
        reply = await asyncio.to_thread(fn, *args)
        try:
            await websocket.send(json.dumps(reply))
        except Exception:
            pass
    task = asyncio.create_task(run())
    _reply_tasks.add(task)
    task.add_done_callback(_reply_tasks.discard)

def _switcher_detail_obj():
    if active_switcher and active_switcher.is_connected():
        return getattr(active_switcher, "detail", None)
    return None

def build_switcher_detail():
    is_atem = SUPPORTED_SWITCHERS.get(CONFIG.get("SWITCHER_MODEL"), {}).get("proto") == "atem"
    detail = _switcher_detail_obj()
    return {"type": "switcher_detail", "atem": is_atem, "connected": bool(detail),
            "state": detail.snapshot() if detail else None}

async def switcher_detail_loop():
    """세부 설정 화면을 보고 있는 접속에만, 값이 바뀌었을 때 보낸다 (스위처 본체에서 바꾼 것도 반영)"""
    last = None
    while True:
        await asyncio.sleep(0.15)
        _switcher_watchers.intersection_update(connected_clients)
        if not _switcher_watchers:
            last = None
            continue
        detail = _switcher_detail_obj()
        mark = (id(detail), detail.revision if detail else 0, CONFIG.get("SWITCHER_MODEL"))
        if mark == last:
            continue
        last = mark
        payload = json.dumps(build_switcher_detail())
        for ws in list(_switcher_watchers):
            try:
                await ws.send(payload)
            except Exception:
                _switcher_watchers.discard(ws)

# ==============================================================================
# 5. 명령 디스패처 및 웹소켓 라우팅
# ==============================================================================
# 웹소켓은 로그인한 브라우저(세션 쿠키), 접속 토큰을 가진 기기, 허브 본체(키오스크)만 쓸 수 있다.
# AVL_HUB_TOKEN 은 로그인 없이 쓰는 기기용 접속 토큰이며, 비어 있으면 로그인만 허용한다
AUTH_TOKEN = os.environ.get("AVL_HUB_TOKEN", "").strip()

# 같은 기기(키오스크 패널)에서 온 접속만 허용하는 명령
LOCAL_ONLY_COMMANDS = {"system_shutdown"}

LOCAL_ADDRS = {"127.0.0.1", "::1", "localhost"}

ACCOUNTS = accounts.AccountStore()

# 자연어 미리보기로 만든 실행 계획 (plan_id -> 계획). 실행 버튼을 누를 때만 장비로 전송
PENDING_PLANS = {}
PLAN_TTL_SEC = 120


def _prune_plans():
    now = time.time()
    for pid in [k for k, v in PENDING_PLANS.items() if now - v["created"] > PLAN_TTL_SEC]:
        PENDING_PLANS.pop(pid, None)


def _nl_catalog():
    sw_model = CONFIG.get("SWITCHER_MODEL", "atem_mini")
    sw_channels = SUPPORTED_SWITCHERS.get(sw_model, {}).get("channels", 4)
    return nlu.build_catalog(load_hub_data(), CONFIG, sw_channels)


async def _run_nl_plan(entry: dict) -> list:
    """미리보기에서 확인한 계획을 순서대로 실행. 실행한 단계 라벨 목록 반환"""
    done = []
    macros = load_hub_data().get("macros", [])
    for step in entry["steps"]:
        cmd = step["command"]
        c_type = cmd.get("type")
        if c_type not in nlu.ALLOWED_COMMAND_TYPES:
            continue
        if c_type == "master_macro_by_idx":
            idx = cmd.get("macro_idx")
            # 미리보기 이후 매크로 목록이 바뀌었으면 실행하지 않음
            if not (isinstance(idx, int) and 0 <= idx < len(macros)
                    and step["label"].endswith(str(macros[idx].get("name", "")).strip())):
                continue
            # 뒤따르는 단계가 매크로를 덮어쓰지 않도록 매크로는 끝까지 기다린다
            await execute_macro_step(macros[idx], idx)
        else:
            await dispatch(cmd, source="nl")
        done.append(step["label"])
    return done


def _ws_ip(websocket):
    return _client_ip(websocket) if websocket is not None else None


def _client_ip(websocket) -> str:
    try:
        return str(websocket.remote_address[0])
    except Exception:
        return ""


def _request_path(websocket) -> str:
    # websockets 13+ (asyncio 구현)과 구버전(legacy) 모두 지원
    req = getattr(websocket, "request", None)
    if req is not None and getattr(req, "path", None):
        return req.path
    return getattr(websocket, "path", "") or ""


def _request_cookies(websocket) -> list:
    # websockets 13+ (asyncio 구현)과 구버전(legacy) 모두 지원
    req = getattr(websocket, "request", None)
    headers = getattr(req, "headers", None) or getattr(websocket, "request_headers", None)
    return headers.get_all("Cookie") if headers else []


def _is_authorized(websocket) -> bool:
    if _client_ip(websocket) in LOCAL_ADDRS:
        return True
    if AUTH_TOKEN:
        query = parse_qs(urlparse(_request_path(websocket)).query)
        token = (query.get("token") or [""])[0]
        if hmac.compare_digest(token.encode("utf-8", "replace"), AUTH_TOKEN.encode()):
            return True
    try:
        return ACCOUNTS.session_user(accounts.token_from_cookies(_request_cookies(websocket))) is not None
    except (accounts.AuthError, OSError) as e:
        print(f"[AUTH ERR] {e}", flush=True)
        return False


async def _drop_unauthorized():
    """로그아웃했거나 지워진 계정으로 이미 열려 있는 연결을 끊는다"""
    for client in list(connected_clients):
        if not _is_authorized(client):
            await client.close(code=4401, reason="unauthorized")


def _hub_sync_payload(hub_data: dict) -> dict:
    return {
        "type": "hub_sync",
        "switcher": hub_data.get("switcher", DEFAULT_DATA["switcher"]),
        "switcher_catalog": SUPPORTED_SWITCHERS,
        "macros": hub_data.get("macros", []),
        "deck_pages": hub_data.get("deck_pages", DEFAULT_DATA["deck_pages"]),
        "schedules": hub_data.get("schedules", []),
        "lighting_cues": hub_data.get("lighting_cues", []),
    }


async def dispatch(data: dict, source: str = "ws", is_local: bool = False, websocket=None):
    """
    반환값이 있으면 명령을 보낸 클라이언트에게만 응답으로 전송된다.
    모든 제어 명령의 단일 진입점.
    웹 UI, 터치 패널, 스케줄러, (향후) 자연어/LLM 레이어가 같은 경로로 장비를 제어한다.
    블로킹 드라이버 호출은 asyncio.to_thread 로 이벤트 루프 밖에서 실행한다.
    """
    c_type = data.get("type")

    if c_type in LOCAL_ONLY_COMMANDS and not is_local:
        print(f"[DISPATCH] 원격 접속의 '{c_type}' 명령 거부 (source={source})", flush=True)
        return

    if c_type == "apply_config":
        new_conf = {k: v for k, v in data.get("config", {}).items() if k not in PERSIST_SKIP}
        changed = {k for k, v in new_conf.items() if CONFIG.get(k) != v}
        CONFIG.update(new_conf)
        persist_config()

        # 바뀐 장비만 재연결 (예: PTZ 카메라 IP 저장 시 ATEM/콘솔 연결은 유지)
        if changed & {"AUDIO_TYPE", "AUDIO_IP", "AUDIO_PORT"} or "AUDIO_TYPE" in new_conf:  # 설정 탭 전체 저장 = 콘솔 재동기화
            p_val = CONFIG.get("AUDIO_PORT")
            port = int(p_val) if p_val else None
            init_audio_driver(CONFIG["AUDIO_TYPE"], CONFIG["AUDIO_IP"], port)
            if hasattr(active_driver, "start"):
                await active_driver.start(CONFIG["AUDIO_IP"])

        if changed & {"SWITCHER_MODEL", "SWITCHER_IP"} or not (active_switcher and active_switcher.is_connected()):
            await asyncio.to_thread(
                init_switcher_driver,
                CONFIG.get("SWITCHER_MODEL", "atem_mini"),
                CONFIG.get("SWITCHER_IP", ""),
            )

        ptz_ctrl.update_config(CONFIG["PTZ_MODE"], CONFIG["PTZ_SERIAL_PORT"], CONFIG["PTZ_BAUDRATE"])

        # 최신 스위처 연결 상태 반영하여 브로드캐스트
        conf_to_send = dict(CONFIG)
        conf_to_send["SWITCHER_CONNECTED"] = active_switcher.is_connected() if active_switcher else False
        conf_to_send["SUPPORTED_CONSOLES"] = list(CONSOLE_REGISTRY.keys())
        conf_to_send["VERIFIED_CONSOLES"] = sorted(VERIFIED_CONSOLES)
        await broadcast({"type": "sys_config", "config": conf_to_send})

        if active_driver and hasattr(active_driver, "load_metadata"):
            await active_driver.load_metadata()

        await broadcast({"type": "sync_complete"})

    elif c_type in ("master_macro_by_idx", "run_deck_macro"):
        m_idx = data.get("macro_idx")
        all_macros = load_hub_data().get("macros", [])
        if isinstance(m_idx, int) and 0 <= m_idx < len(all_macros):
            asyncio.create_task(execute_macro_step(all_macros[m_idx], m_idx))

    elif c_type == "master_macro":
        macro = data.get("macro")
        if isinstance(macro, dict):
            asyncio.create_task(execute_macro_step(macro, data.get("macro_idx")))

    elif c_type in ("update_hub_data", "update_macros"):
        current_data = load_hub_data()
        new_macros = data.get("macros", current_data.get("macros", []))
        new_pages = data.get("deck_pages", current_data.get("deck_pages", DEFAULT_DATA["deck_pages"]))
        new_switcher = data.get("switcher", current_data.get("switcher", DEFAULT_DATA["switcher"]))

        print(f"[서버] update_hub_data 수신: 스위처 {new_switcher.get('model')} ({new_switcher.get('ip')})", flush=True)

        if new_switcher.get("model") != CONFIG.get("SWITCHER_MODEL") or new_switcher.get("ip") != CONFIG.get("SWITCHER_IP"):
            await asyncio.to_thread(
                init_switcher_driver,
                new_switcher.get("model", "atem_mini"),
                new_switcher.get("ip", ""),
            )

        # aliases 등 UI 가 모르는 키도 보존
        new_data = dict(current_data)
        new_data.update({
            "switcher": new_switcher,
            "macros": new_macros,
            "deck_pages": new_pages,
            "schedules": current_data.get("schedules", []),
            "lighting_cues": data.get("lighting_cues", current_data.get("lighting_cues", [])),
        })
        save_hub_data(new_data)
        await broadcast(_hub_sync_payload(new_data))

    elif c_type == "update_schedules":
        current_data = load_hub_data()
        current_data["schedules"] = data.get("schedules", [])
        save_hub_data(current_data)
        await broadcast(_hub_sync_payload(current_data))

    elif c_type == "recall":
        if active_driver:
            await asyncio.to_thread(active_driver.handle_recall, data.get("action"), data.get("num"), data.get("target"))

    elif c_type == "fader":
        if active_driver:
            val = float(data.get("value", 0.0))
            active_driver.handle_fader(str(data.get("target")), val)

    elif c_type == "mute":
        if active_driver:
            m_val = int(data.get("value", 0))
            active_driver.handle_mute(str(data.get("target")), m_val)

    elif c_type == "ptz":
        cam = int(data.get("cam", 1))
        preset = int(data.get("preset", 1))
        ptz_ctrl.send_preset(cam, preset, CONFIG["PTZ_CAMERAS"])

    elif c_type == "ptz_move":
        ptz_ctrl.move(int(data.get("cam", 1)), str(data.get("dir", "stop")), int(data.get("speed", 8)), CONFIG["PTZ_CAMERAS"])

    elif c_type == "ptz_zoom":
        ptz_ctrl.zoom(int(data.get("cam", 1)), str(data.get("dir", "stop")), int(data.get("speed", 4)), CONFIG["PTZ_CAMERAS"])

    elif c_type == "ptz_focus":
        ptz_ctrl.focus(int(data.get("cam", 1)), str(data.get("mode", "auto")), CONFIG["PTZ_CAMERAS"])

    elif c_type == "ptz_home":
        ptz_ctrl.home(int(data.get("cam", 1)), CONFIG["PTZ_CAMERAS"])

    elif c_type == "ptz_store":
        cam = int(data.get("cam", 1))
        preset = int(data.get("preset", 1))
        ptz_ctrl.store_preset(cam, preset, CONFIG["PTZ_CAMERAS"])
        await broadcast({"type": "system", "log": f"📷 CAM {cam} preset {preset} saved"})

    elif c_type == "ptz_detail_read":
        _reply_later(websocket, lambda: {"type": "ptz_detail", **ptz_detail.read(
            int(data.get("cam", 1)), data.get("group"), CONFIG["PTZ_CAMERAS"])})

    elif c_type == "ptz_detail_set":
        _reply_later(websocket, lambda: {"type": "ptz_detail_result", **ptz_detail.set(
            int(data.get("cam", 1)), data.get("key"), data.get("value"), CONFIG["PTZ_CAMERAS"])})

    elif c_type == "ptz_cam_option":
        # 허브에 저장하는 카메라별 설정: 조작 방향, 기본 속도, 프리셋 이름
        cam, key, value = str(data.get("cam")), data.get("key"), data.get("value")
        conf = CONFIG["PTZ_CAMERAS"].get(cam)
        if conf is None:
            return
        if key in ("inv_pan", "inv_tilt"):
            conf[key] = bool(value)
        elif key == "speed":
            conf[key] = max(1, min(18, int(value)))
        elif key == "preset_name":
            names = dict(conf.get("preset_names") or {})
            n, name = int(value["n"]), str(value.get("name") or "").strip()[:20]
            names.pop(str(n), None)
            if name and 1 <= n <= 254:
                names[str(n)] = name
            key, conf["preset_names"] = "preset_names", names
        else:
            return
        persist_config()
        await broadcast({"type": "ptz_cam_option", "cam": cam, "options": {key: conf[key]}})

    elif c_type == "switcher_input_name":
        # ATEM 이 아닌 스위처의 입력 이름 (허브 화면 표시용)
        current_data = load_hub_data()
        sw_conf = dict(current_data.get("switcher") or DEFAULT_DATA["switcher"])
        names = dict(sw_conf.get("input_names") or {})
        names[str(int(data.get("n")))] = str(data.get("name") or "").strip()[:20]
        sw_conf["input_names"] = {k: v for k, v in names.items() if v}
        current_data["switcher"] = sw_conf
        save_hub_data(current_data)
        await broadcast(_hub_sync_payload(current_data))

    elif c_type == "switcher_watch":
        if data.get("on"):
            _switcher_watchers.add(websocket)
            return build_switcher_detail()
        _switcher_watchers.discard(websocket)

    elif c_type == "switcher_set":
        detail = _switcher_detail_obj()
        result = {"type": "switcher_set_result", "key": data.get("key"), "ok": False}
        if not detail:
            return {**result, "message": "The switcher isn't connected."}
        try:
            detail.execute(str(data.get("key")), data.get("value"), data.get("n", 0))
        except (TypeError, ValueError, KeyError) as e:
            return {**result, "message": str(e)}
        except OSError:
            return {**result, "message": "Couldn't send the command to the switcher."}
        return {**result, "ok": True}

    elif c_type == "switcher":
        ch = int(data.get("channel", 1))
        await asyncio.to_thread(send_switcher_cut, ch)
        await broadcast_status()

    elif c_type == "lighting":
        cue = float(data.get("cue"))
        send_lighting_cue(cue)
        HUB_STATE["light_cue"] = cue
        await broadcast({"type": "system", "log": f"💡 Lighting cue {cue:g}"})

    elif c_type == "power":
        send_power_relay(int(data.get("channel")), int(data.get("state")))

    elif c_type and c_type.startswith("mixer_"):
        # 채널 상세 화면 (mixer.html): 게인/EQ/다이내믹스/센드/미터
        await handle_mixer_message(active_driver, data, websocket)

    elif c_type == "system_shutdown":
        os.system("sudo shutdown -h now")

    elif c_type == "discover_devices":
        # 장비 IP 자동 검색: 제조사 '검색' 질의만 보내고 제어 명령은 보내지 않는다
        print(f"[DISCOVERY] 장비 검색 시작 (source={source})", flush=True)
        res = await asyncio.to_thread(discovery.scan)
        print(f"[DISCOVERY] {len(res.get('devices', []))}대 발견 ({res.get('seconds')}초)", flush=True)
        return {"type": "discovery_result", **res}

    elif c_type == "ptz_check":
        # 읽기 전용 VISCA 질의로 맞는 포트/전송 방식을 찾는다 (카메라는 움직이지 않음, 설정도 저장하지 않음)
        res = await asyncio.to_thread(ptz_check.check_camera, data.get("ip"), data.get("port"), data.get("proto"), _ping)
        print(f"[PTZ CHECK] {res['ip']} -> {res['message']}", flush=True)
        return {"type": "ptz_check_result", "cam": data.get("cam"), **res}

    elif c_type == "nl_preview":
        # 자연어 해석만 하고 장비에는 아무것도 보내지 않음
        plan = await asyncio.to_thread(nlu.make_plan, str(data.get("text", "")), _nl_catalog(), CONFIG)
        plan_id = None
        if plan["steps"]:
            _prune_plans()
            plan_id = uuid.uuid4().hex[:12]
            PENDING_PLANS[plan_id] = {"created": time.time(), "text": plan["text"], "steps": plan["steps"]}
        print(f"[NL] '{plan['text']}' -> {[s['label'] for s in plan['steps']]} ({plan['source']})", flush=True)
        audit.record("preview", source=source, client=_ws_ip(websocket), plan_id=plan_id, text=plan["text"],
                     parser=plan["source"], steps=[s["label"] for s in plan["steps"]],
                     errors=plan["errors"], clarify=plan["clarify"])
        return {
            "type": "nl_plan",
            "plan_id": plan_id,
            "text": plan["text"],
            "source": plan["source"],
            "steps": [s["label"] for s in plan["steps"]],
            "errors": plan["errors"],
            "clarify": plan["clarify"],
        }

    elif c_type == "nl_execute":
        _prune_plans()
        plan_id = str(data.get("plan_id", ""))
        entry = PENDING_PLANS.pop(plan_id, None)
        if not entry:
            audit.record("expired", source=source, client=_ws_ip(websocket), plan_id=plan_id)
            return {"type": "nl_result", "ok": False, "plan_id": plan_id,
                    "error": "This plan expired. Press Preview again."}
        done = await _run_nl_plan(entry)
        audit.record("execute", source=source, client=_ws_ip(websocket), plan_id=plan_id,
                     text=entry["text"], executed=done)
        await broadcast({"type": "system", "log": f"✔ Command run: {entry['text']}"})
        return {"type": "nl_result", "ok": True, "plan_id": plan_id, "executed": done}

    else:
        print(f"[DISPATCH] 알 수 없는 명령 무시: {c_type} (source={source})", flush=True)


async def ws_handler(websocket):
    if not _is_authorized(websocket):
        print(f"[WS 거부] 로그인 필요: {_client_ip(websocket)}", flush=True)
        await websocket.close(code=4401, reason="unauthorized")
        return

    is_local = _client_ip(websocket) in LOCAL_ADDRS
    connected_clients.add(websocket)
    print(f"[WS 접속] 클라이언트 연결됨. 현재 총 접속 수: {len(connected_clients)}", flush=True)
    try:
        conf_payload = dict(CONFIG)
        conf_payload["SWITCHER_CONNECTED"] = active_switcher.is_connected() if active_switcher else False
        conf_payload["SUPPORTED_CONSOLES"] = list(CONSOLE_REGISTRY.keys())
        conf_payload["VERIFIED_CONSOLES"] = sorted(VERIFIED_CONSOLES)
        await websocket.send(json.dumps({
            "type": "sys_config",
            "config": conf_payload
        }))

        await websocket.send(json.dumps(_hub_sync_payload(load_hub_data())))

        if active_driver and hasattr(active_driver, "load_metadata"):
            await active_driver.load_metadata()

        await websocket.send(json.dumps({"type": "sync_complete"}))
        await websocket.send(json.dumps(build_status()))

        async for msg in websocket:
            if not _is_authorized(websocket):
                await websocket.close(code=4401, reason="unauthorized")
                break
            print(f"[WS 수신 Raw] {msg[:100]}...", flush=True)
            try:
                data = json.loads(msg)
                if isinstance(data, dict):
                    reply = await dispatch(data, source="ws", is_local=is_local, websocket=websocket)
                    if reply:
                        await websocket.send(json.dumps(reply))
            except Exception as e:
                # 명령 하나가 실패해도 연결은 유지
                print(f"[WS 명령 오류] {e}", flush=True)

    except Exception as e:
        print(f"[WS ERROR] {e}", flush=True)
    finally:
        connected_clients.discard(websocket)
        print(f"[WS 종료] 클라이언트 연결 해제. 남은 연결 수: {len(connected_clients)}", flush=True)

# ==============================================================================
# 6. 정적 웹 서버 및 메인 진입점
# ==============================================================================
# 웹 서버로 내보내는 파일: 프로그램 폴더 맨 위의 화면 파일만. 소스(.py), 설정(hub_config.json),
# 설치 스크립트, 하위 폴더(docs, tests 등)는 내려받을 수 없다
PUBLIC_EXTS = {".html", ".js", ".css", ".png", ".jpg", ".jpeg", ".svg", ".ico", ".woff", ".woff2", ".ttf"}


def _is_public_path(request_path: str) -> bool:
    path = unquote(urlparse(request_path).path)
    if path in ("", "/"):
        return True
    name = path[1:] if path.startswith("/") else path
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return False
    return os.path.splitext(name)[1].lower() in PUBLIC_EXTS


def run_http_server():
    class QuietHandler(accounts.AuthApiMixin, http.server.SimpleHTTPRequestHandler):
        store = ACCOUNTS

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=BASE_DIR, **kwargs)

        def do_GET(self):
            if not _is_public_path(self.path):
                self.send_error(404)
                return
            super().do_GET()

        def do_HEAD(self):
            if not _is_public_path(self.path):
                self.send_error(404)
                return
            super().do_HEAD()

        def log_message(self, format, *args):
            pass

    # 느린 접속 하나가 화면 로딩이나 로그인을 막지 않도록 접속마다 스레드를 쓴다
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    socketserver.ThreadingTCPServer.daemon_threads = True
    with socketserver.ThreadingTCPServer(("", CONFIG["HTTP_PORT"]), QuietHandler) as httpd:
        httpd.serve_forever()

# LLM_* 는 환경변수(AVL_LLM_*)가 기준이라 파일에 저장하지 않는다
PERSIST_SKIP = {"HTTP_PORT", "WS_PORT", "SWITCHER_CONNECTED", "SUPPORTED_CONSOLES", "VERIFIED_CONSOLES",
                "LLM_URL", "LLM_API", "LLM_MODEL", "LLM_THINK", "LLM_KEEP_ALIVE", "LLM_TIMEOUT"}

def persist_config():
    """하드웨어 설정 탭에서 바꾼 값(IP/포트/PTZ 카메라 등)을 hub_config.json 에 저장 → 재부팅 후에도 유지"""
    data = load_hub_data()
    data["config"] = {k: v for k, v in CONFIG.items() if k not in PERSIST_SKIP}
    save_hub_data(data)

def restore_config():
    saved = load_hub_data().get("config") or {}
    for k, v in saved.items():
        if k not in PERSIST_SKIP:
            CONFIG[k] = v
    if saved:
        print(f"[*] 저장된 하드웨어 설정 복원: {', '.join(sorted(saved.keys()))}", flush=True)

async def main():
    restore_config()
    try:
        if not ACCOUNTS.has_users():
            print(f"[AUTH] 아직 계정이 없습니다. 관리자 화면에서 회원가입하세요. 가입 코드: {ACCOUNTS.join_code()}", flush=True)
    except (accounts.AuthError, OSError) as e:
        print(f"[AUTH ERR] {e}", flush=True)
    ptz_ctrl.update_config(CONFIG["PTZ_MODE"], CONFIG["PTZ_SERIAL_PORT"], CONFIG["PTZ_BAUDRATE"])
    threading.Thread(target=run_http_server, daemon=True).start()

    init_audio_driver(CONFIG["AUDIO_TYPE"], CONFIG["AUDIO_IP"], CONFIG["AUDIO_PORT"])
    if hasattr(active_driver, "start"):
        await active_driver.start(CONFIG["AUDIO_IP"])

    hub_data = load_hub_data()
    sw_conf = hub_data.get("switcher", {})
    sw_model = sw_conf.get("model", CONFIG["SWITCHER_MODEL"])
    sw_ip = sw_conf.get("ip", CONFIG["SWITCHER_IP"])
    init_switcher_driver(sw_model, sw_ip)

    asyncio.create_task(scheduler_loop())
    asyncio.create_task(switcher_detail_loop())
    asyncio.create_task(status_loop())
    asyncio.create_task(reachability_loop())
    if CONFIG.get("LLM_URL"):
        asyncio.create_task(asyncio.to_thread(nlu.warm_up, CONFIG))

    async with websockets.serve(ws_handler, "0.0.0.0", CONFIG["WS_PORT"]):
        print(f"=== Unified Master Controller Ready: http://localhost:{CONFIG['HTTP_PORT']}/index.html ===", flush=True)
        await asyncio.Future()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        if active_driver and hasattr(active_driver, "stop"):
            active_driver.stop()
        if active_switcher and hasattr(active_switcher, "disconnect"):
            active_switcher.disconnect()
        ptz_ctrl.close()
