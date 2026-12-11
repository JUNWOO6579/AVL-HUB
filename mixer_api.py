"""
채널 상세 화면(mixer.html)용 WebSocket 메시지 처리.

server.py 에는 한 줄만 추가한다:
    elif c_type.startswith("mixer_"): await handle_mixer_message(active_driver, data, websocket)

클라이언트 -> 서버
  {"type":"mixer_strip_get", "target":"ch/1"}           스키마 응답 + 현재값 요청
  {"type":"mixer_param_set", "target":"ch/1", "key":"eq1_gain", "value":3.0}
  {"type":"mixer_names_get", "targets":["ch/1", ...]}   채널 이름 일괄 요청
  {"type":"mixer_meters", "on":true}                    5초마다 다시 보내야 유지됨
서버 -> 클라이언트
  {"type":"mixer_schema", "target", "model", "params":[...]}   요청한 클라이언트에만
  {"type":"mixer_param",  "target", "key", "value"}             전체 브로드캐스트
  {"type":"mixer_meters", "values":{"ch/1": -23.4, ...}}         전체 브로드캐스트 (dBFS)
"""
import json

MAX_NAME_TARGETS = 200


async def handle_mixer_message(driver, data: dict, websocket=None) -> bool:
    c_type = data.get("type", "")
    if not driver:
        return False
    try:
        if c_type == "mixer_strip_get":
            target = str(data.get("target", "ch/1"))
            if websocket is not None:
                await websocket.send(json.dumps({
                    "type": "mixer_schema",
                    "target": target,
                    "model": getattr(driver, "name", ""),
                    "verified": getattr(driver, "VERIFIED", False),
                    "params": driver.strip_schema(target),
                }))
            driver.request_strip(target)
        elif c_type == "mixer_param_set":
            driver.set_param(str(data.get("target")), str(data.get("key")), data.get("value"))
        elif c_type == "mixer_names_get":
            targets = [str(t) for t in (data.get("targets") or [])][:MAX_NAME_TARGETS]
            driver.request_names(targets)
        elif c_type == "mixer_meters":
            driver.set_meters(bool(data.get("on", True)))
        else:
            return False
    except Exception as e:  # 한 기종 드라이버 오류가 WebSocket 연결을 끊지 않도록
        print(f"[MIXER API] {c_type} 처리 오류: {e!r}", flush=True)
    return True
