"""
자연어 명령 → 허브 제어 명령 변환 (미리보기 후 실행)

흐름
  1. 규칙 매칭: 매크로 이름, "카메라 1 프리셋 2", "보컬 뮤트" 같은 정형 표현을 바로 해석
  2. 규칙으로 다 해석하지 못하면, LLM_URL 이 설정된 경우 로컬 LLM(Ollama / llama.cpp 등)에 질의
  3. 어떤 경로든 결과는 허용 목록(ALLOWED_ACTIONS)으로 검증한 뒤 dispatch 명령으로 변환

LLM 은 장비 명령(OSC 주소 등)을 직접 만들지 않고, 아래 JSON 스키마의 "의도"만 출력한다.
전원, 셧다운, 설정 변경은 허용 목록에 없으므로 자연어로는 실행할 수 없다.
"""
import difflib
import json
import re
import urllib.request

# 자연어로 실행 가능한 동작 (이 목록 밖의 동작은 전부 거부)
ALLOWED_ACTIONS = ["run_macro", "mute", "unmute", "fader", "switcher", "ptz", "lighting", "recall"]

# 자연어 계획이 만들어낼 수 있는 dispatch 명령 타입 (실행 직전에 한 번 더 확인)
ALLOWED_COMMAND_TYPES = {"master_macro_by_idx", "mute", "fader", "switcher", "ptz", "lighting", "recall"}

TARGET_PREFIXES = {"ch", "aux", "dca", "main", "bus", "mtx"}

INTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "actions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ALLOWED_ACTIONS},
                    "macro": {"type": "string"},
                    "target": {"type": "string"},
                    "level": {"type": "number"},
                    "channel": {"type": "integer"},
                    "cam": {"type": "integer"},
                    "preset": {"type": "integer"},
                    "cue": {"type": "number"},
                    "snapshot": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
        "clarify": {"type": "string"},
    },
    "required": ["actions"],
}


# ------------------------------------------------------------------------------
# 카탈로그: 현재 허브에 실제로 존재하는 대상 목록
# ------------------------------------------------------------------------------
def build_catalog(hub_data: dict, config: dict, switcher_channels: int = 4) -> dict:
    macros = [
        {"idx": i, "name": str(m.get("name", "")).strip(), "desc": str(m.get("desc", ""))}
        for i, m in enumerate(hub_data.get("macros", []))
        if str(m.get("name", "")).strip()
    ]
    # hub_config.json 의 "aliases": {"보컬": "ch/3", "목사님 마이크": "ch/1"} 처럼 별칭 지정
    aliases = {str(k).strip(): str(v).strip() for k, v in hub_data.get("aliases", {}).items() if str(k).strip()}
    cams = sorted(int(k) for k in config.get("PTZ_CAMERAS", {}).keys() if str(k).isdigit()) or [1]
    return {
        "macros": macros,
        "aliases": aliases,
        "switcher_channels": int(switcher_channels or 4),
        "cams": cams,
    }


# ------------------------------------------------------------------------------
# 대상(채널) 이름 정규화
# ------------------------------------------------------------------------------
def normalize_target(raw, catalog):
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    aliases = catalog.get("aliases", {})
    if s in aliases:
        return aliases[s]
    low = s.lower().replace(" ", "")
    for name, tgt in aliases.items():
        if name.replace(" ", "").lower() == low:
            return tgt
    m = re.fullmatch(r"(ch|aux|dca|main|bus|mtx|채널|버스)/?(\d+)", low)
    if m:
        prefix = {"채널": "ch", "버스": "bus"}.get(m.group(1), m.group(1))
        return f"{prefix}/{int(m.group(2))}"
    if low in ("main", "메인", "mainlr", "메인lr"):
        return "main/1"
    return None


def find_macro(text, catalog, cutoff=0.75):
    t = text.replace(" ", "").lower()
    if not t:
        return None
    best = None
    for m in catalog["macros"]:
        name = m["name"].replace(" ", "").lower()
        if not name:
            continue
        if name == t or (len(name) >= 2 and name in t):
            # 더 긴 이름이 더 구체적인 일치
            if best is None or len(name) > len(best["name"].replace(" ", "")):
                best = m
    if best:
        return best
    names = {m["name"].replace(" ", "").lower(): m for m in catalog["macros"]}
    close = difflib.get_close_matches(t, list(names.keys()), n=1, cutoff=cutoff)
    return names[close[0]] if close else None


# ------------------------------------------------------------------------------
# 1단계: 규칙 기반 해석
# ------------------------------------------------------------------------------
_CLAUSE_SPLIT = re.compile(r"\s*(?:,|그리고|하고\s|및|그 다음|다음에)\s*")
_TARGET_RE = r"(?:(채널|ch|aux|dca|버스|bus|mtx)\s*/?\s*(\d+)|(메인|main))"
_UNMUTE_WORDS = r"(언뮤트|뮤트\s*해제|unmute|켜|열어|살려|on\b)"
_MUTE_WORDS = r"(뮤트|mute|꺼|끄|닫아|죽여|off\b)"


def _find_target_in(clause, catalog):
    low = clause.lower()
    m = re.search(_TARGET_RE, low)
    if m:
        if m.group(3):
            return "main/1"
        return normalize_target(f"{m.group(1)}/{m.group(2)}", catalog)
    # 별칭은 긴 것부터 검사 ("보컬2" 가 "보컬" 보다 먼저)
    for name in sorted(catalog.get("aliases", {}), key=len, reverse=True):
        if name.lower().replace(" ", "") in low.replace(" ", ""):
            return catalog["aliases"][name]
    return None


def _parse_clause(clause, catalog):
    c = clause.strip()
    low = c.lower()
    if not c:
        return []

    # PTZ: "1번 카메라 3번 프리셋", "카메라 2 프리셋 4"
    m = re.search(r"(?:(\d+)\s*번?\s*(?:카메라|캠|cam)|(?:카메라|캠|cam)\s*(\d+))", low)
    if m:
        cam = int(m.group(1) or m.group(2))
        rest = low[m.end():]
        p = (re.search(r"(?:프리셋|preset|위치)\s*(\d+)", rest)
             or re.search(r"(\d+)\s*번?\s*(?:프리셋|preset|위치)", rest))
        if p:
            return [{"action": "ptz", "cam": cam, "preset": int(p.group(1))}]

    # 스위처: "스위처 2", "2번 화면으로", "입력 3"
    m = re.search(r"(?:(?:스위처|화면|입력|input)\s*(\d+)|(\d+)\s*번?\s*(?:화면|입력|소스))", low)
    if m:
        return [{"action": "switcher", "channel": int(m.group(1) or m.group(2))}]

    # 조명 큐: "조명 큐 3", "큐 2.5"
    m = re.search(r"(?:조명\s*)?(?:큐|cue)\s*(\d+(?:\.\d+)?)", low)
    if m:
        return [{"action": "lighting", "cue": float(m.group(1))}]

    # 스냅샷 리콜: "스냅샷 2", "씬 3번"
    m = re.search(r"(?:스냅샷|스냅|snapshot|씬|scene)\s*(\d+)", low)
    if m:
        return [{"action": "recall", "snapshot": int(m.group(1))}]

    target = _find_target_in(c, catalog)
    if target:
        # 페이더: "보컬 70%", "채널 3 페이더 50퍼센트"
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:%|퍼센트|프로)", low)
        if m:
            return [{"action": "fader", "target": target, "level": float(m.group(1))}]
        if re.search(_UNMUTE_WORDS, low):
            return [{"action": "unmute", "target": target}]
        if re.search(_MUTE_WORDS, low):
            return [{"action": "mute", "target": target}]

    macro = find_macro(c, catalog)
    if macro:
        return [{"action": "run_macro", "macro": macro["name"]}]
    return None


def rule_parse(text, catalog):
    """(intents, 해석 못 한 구절 목록)"""
    # 문장 전체가 매크로 이름과 일치하면 그것을 우선
    whole = find_macro(text.strip(), catalog, cutoff=0.85)
    if whole and whole["name"].replace(" ", "").lower() == text.replace(" ", "").lower():
        return [{"action": "run_macro", "macro": whole["name"]}], []
    intents, unparsed = [], []
    for clause in _CLAUSE_SPLIT.split(text):
        if not clause.strip():
            continue
        r = _parse_clause(clause, catalog)
        if r is None:
            unparsed.append(clause.strip())
        else:
            intents.extend(r)
    return intents, unparsed


# ------------------------------------------------------------------------------
# 2단계: 로컬 LLM
# ------------------------------------------------------------------------------
def _system_prompt(catalog):
    macros = ", ".join(f'"{m["name"]}"' for m in catalog["macros"]) or "(없음)"
    aliases = ", ".join(f'{k}={v}' for k, v in catalog["aliases"].items()) or "(없음)"
    return (
        "너는 회의·행사·공연 음향·영상·조명 컨트롤러의 명령 해석기다. 사용자의 한국어 명령을 JSON 으로만 바꾼다.\n"
        f"action 종류: {', '.join(ALLOWED_ACTIONS)}\n"
        "- run_macro: macro 에 아래 매크로 이름 중 하나를 그대로 쓴다\n"
        "- mute / unmute: target 은 ch/N, aux/N, dca/N, main/1 형식 또는 별칭\n"
        "- fader: target 과 level(0~100 퍼센트)\n"
        f"- switcher: channel 1~{catalog['switcher_channels']}\n"
        f"- ptz: cam ({', '.join(map(str, catalog['cams']))}) 과 preset 번호\n"
        "- lighting: cue 번호\n"
        "- recall: snapshot 번호\n"
        f"매크로: {macros}\n"
        f"채널 별칭: {aliases}\n"
        "목록에 없는 것을 지어내지 마라. 확실하지 않으면 actions 를 비우고 clarify 에 되물을 질문을 쓴다.\n"
        '예) "스피치 준비해줘" -> {"actions":[{"action":"run_macro","macro":"스피치"}]}\n'
        '예) "2번 카메라 3번 위치로 하고 채널 4 꺼" -> {"actions":[{"action":"ptz","cam":2,"preset":3},{"action":"mute","target":"ch/4"}]}'
    )


DEFAULT_MODEL = "qwen3:4b"


def _think_value(model, config):
    """
    Ollama 의 think 옵션. 생각(추론) 모드가 있는 모델은 끄지 않으면 답이 길어져 N100 에서 느리다.
    생각 모드가 없는 모델에 think 를 보내면 Ollama 가 오류를 내므로, 아래 경우에만 보낸다.
      - AVL_LLM_THINK=false/true 로 직접 지정한 경우 그 값
      - 지정이 없으면 이름이 qwen3 / deepseek-r1 로 시작하는 모델만 false
    """
    v = str(config.get("LLM_THINK", "")).strip().lower()
    if v in ("false", "0", "no", "off"):
        return False
    if v in ("true", "1", "yes", "on"):
        return True
    name = str(model).lower().split("/")[-1]
    if name.startswith(("qwen3", "deepseek-r1")):
        return False
    return None


def _keep_alive(config):
    """모델을 메모리에 계속 올려 둘 시간. 기본 -1(계속). 숫자면 초, 문자열이면 Ollama 형식(예: 30m)."""
    v = config.get("LLM_KEEP_ALIVE", -1)
    try:
        return int(v)
    except (TypeError, ValueError):
        return str(v)


def _ollama_payload(model, messages, config, max_tokens=256):
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "format": INTENT_SCHEMA,
        "keep_alive": _keep_alive(config),
        "options": {"temperature": 0, "num_predict": max_tokens},
    }
    think = _think_value(model, config)
    if think is not None:
        payload["think"] = think
    return payload


def warm_up(config):
    """
    부팅 직후 모델을 메모리에 미리 올려 첫 명령의 지연을 없앤다(Ollama 전용, 실패해도 무시).
    Ollama 는 prompt 없이 /api/generate 를 부르면 모델만 올린다.
    """
    base = str(config.get("LLM_URL", "")).rstrip("/")
    if not base or str(config.get("LLM_API", "ollama")).lower() != "ollama":
        return False
    try:
        _http_post_json(f"{base}/api/generate",
                        {"model": config.get("LLM_MODEL", DEFAULT_MODEL), "keep_alive": _keep_alive(config)},
                        float(config.get("LLM_WARMUP_TIMEOUT", 120)))
        return True
    except Exception as e:
        print(f"[NL] LLM 예열 실패(무시): {e}", flush=True)
        return False


def _http_post_json(url, payload, timeout):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def llm_parse(text, catalog, config):
    """LLM 에 질의해 (intents, clarify) 반환. 블로킹 함수이므로 to_thread 로 호출할 것."""
    base = str(config.get("LLM_URL", "")).rstrip("/")
    model = config.get("LLM_MODEL", DEFAULT_MODEL)
    api = str(config.get("LLM_API", "ollama")).lower()
    timeout = float(config.get("LLM_TIMEOUT", 30))
    max_tokens = int(config.get("LLM_MAX_TOKENS", 256))
    messages = [
        {"role": "system", "content": _system_prompt(catalog)},
        {"role": "user", "content": text},
    ]

    if api == "openai":
        # llama.cpp llama-server, LM Studio, vLLM 등 OpenAI 호환 서버
        res = _http_post_json(f"{base}/v1/chat/completions", {
            "model": model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "avl_intent", "schema": INTENT_SCHEMA},
            },
        }, timeout)
        content = res["choices"][0]["message"]["content"]
    else:
        # Ollama 네이티브 API (format 에 JSON 스키마 지정)
        res = _http_post_json(f"{base}/api/chat", _ollama_payload(model, messages, config, max_tokens), timeout)
        content = res["message"]["content"]

    data = json.loads(content)
    actions = data.get("actions", []) if isinstance(data, dict) else []
    clarify = data.get("clarify", "") if isinstance(data, dict) else ""
    return [a for a in actions if isinstance(a, dict)], str(clarify or "")


# ------------------------------------------------------------------------------
# 3단계: 검증 → dispatch 명령
# ------------------------------------------------------------------------------
def _to_int(v):
    try:
        f = float(v)
        return int(f) if f == int(f) else None
    except (TypeError, ValueError):
        return None


def validate(intents, catalog):
    """의도 목록을 검증해 (steps, errors) 반환. steps 는 [{"label", "command"}]"""
    steps, errors = [], []
    for it in intents:
        act = it.get("action")
        if act not in ALLOWED_ACTIONS:
            errors.append(f"Not allowed: {act}")
            continue

        if act == "run_macro":
            m = find_macro(str(it.get("macro", "")), catalog, cutoff=0.8)
            if not m:
                errors.append(f"No such preset: {it.get('macro')}")
                continue
            steps.append({"label": f"Run preset: {m['name']}",
                          "command": {"type": "master_macro_by_idx", "macro_idx": m["idx"]}})

        elif act in ("mute", "unmute"):
            t = normalize_target(it.get("target"), catalog)
            if not t:
                errors.append(f"Unknown channel: {it.get('target')}")
                continue
            steps.append({"label": f"{'Mute' if act == 'mute' else 'Unmute'} {t}",
                          "command": {"type": "mute", "target": t, "value": 1 if act == "mute" else 0}})

        elif act == "fader":
            t = normalize_target(it.get("target"), catalog)
            try:
                lv = float(it.get("level"))
            except (TypeError, ValueError):
                lv = None
            if not t or lv is None or not (0 <= lv <= 100):
                errors.append(f"Check the fader value: {it.get('target')} {it.get('level')}")
                continue
            steps.append({"label": f"{t} fader {lv:g}%",
                          "command": {"type": "fader", "target": t, "value": round(lv / 100.0, 4)}})

        elif act == "switcher":
            ch = _to_int(it.get("channel"))
            if ch is None or not (1 <= ch <= catalog["switcher_channels"]):
                errors.append(f"Switcher input out of range: {it.get('channel')} (1–{catalog['switcher_channels']})")
                continue
            steps.append({"label": f"Switcher to input {ch}", "command": {"type": "switcher", "channel": ch}})

        elif act == "ptz":
            cam, pre = _to_int(it.get("cam")), _to_int(it.get("preset"))
            if cam not in catalog["cams"] or pre is None or not (1 <= pre <= 255):
                errors.append(f"Check camera/preset: camera {it.get('cam')} preset {it.get('preset')}")
                continue
            steps.append({"label": f"Camera {cam} preset {pre}", "command": {"type": "ptz", "cam": cam, "preset": pre}})

        elif act == "lighting":
            try:
                cue = float(it.get("cue"))
            except (TypeError, ValueError):
                cue = -1
            if not (0 < cue < 10000):
                errors.append(f"Check the lighting cue: {it.get('cue')}")
                continue
            steps.append({"label": f"Lighting cue {cue:g}", "command": {"type": "lighting", "cue": cue}})

        elif act == "recall":
            n = _to_int(it.get("snapshot"))
            if n is None or not (1 <= n <= 500):
                errors.append(f"Check the snapshot number: {it.get('snapshot')}")
                continue
            steps.append({"label": f"Recall console snapshot {n}",
                          "command": {"type": "recall", "action": "direct", "num": n}})
    return steps, errors


def make_plan(text, catalog, config):
    """
    자연어 → 실행 계획. 장비에는 아무것도 보내지 않는다.
    반환: {"text", "source", "steps", "errors", "clarify"}
    """
    # 제어 문자 제거 + 길이 제한(300자): 비정상 입력이 LLM 에 그대로 들어가지 않도록
    text = "".join(ch for ch in (text or "") if ch.isprintable() or ch == " ").strip()[:300]
    plan = {"text": text, "source": "rule", "steps": [], "errors": [], "clarify": ""}
    if not text:
        plan["errors"].append("The command is empty")
        return plan

    intents, unparsed = rule_parse(text, catalog)
    use_llm = bool(config.get("LLM_URL")) and (unparsed or not intents)

    if use_llm:
        try:
            intents, plan["clarify"] = llm_parse(text, catalog, config)
            plan["source"] = "llm"
            unparsed = []
        except Exception as e:
            plan["errors"].append(f"LLM call failed, using the rule parser only: {e}")

    plan["steps"], errs = validate(intents, catalog)
    plan["errors"].extend(errs)
    if unparsed:
        plan["errors"].append("Couldn't understand: " + ", ".join(unparsed))
    if not plan["steps"] and not plan["errors"] and not plan["clarify"]:
        plan["errors"].append("Found nothing to run")
    return plan
