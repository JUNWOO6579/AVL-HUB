# 디지털 믹서 지원 현황과 로드맵

AVL HUB 는 `consoles/` 의 드라이버로 믹서를 제어한다. 모든 드라이버는 같은 API
(`handle_fader / handle_mute / handle_recall / load_metadata`)를 쓰므로 `server.py`,
매크로, 스케줄러는 기종이 바뀌어도 그대로 동작한다.

## 1. 지원 현황

| 제조사 / 기종 | 프로토콜 | 포트 | 공개 여부 | 드라이버 | 상태 |
|---|---|---|---|---|---|
| Behringer WING (Compact/Rack) | OSC / UDP | 2223 | 공식 문서 | `WING` | **실기 검증됨** (리콜/페이더/뮤트 명령). 비동기 구조는 실기 미검증 |
| Behringer X32 / Midas M32 | OSC / UDP | 10023 | 커뮤니티 문서 (P. Maillot) | `X32`, `M32` | 가짜 믹서 테스트만 |
| Behringer X Air / Midas MR | OSC / UDP | 10024 | 공식 문서 | `XR18`, `MR18` | 가짜 믹서 테스트만 |
| Yamaha DM3 / DM7 / TF / CL / QL / RIVAGE PM | RCP (텍스트) / TCP | 49280 | 반공개 (Yamaha 일부 공개, 커뮤니티 정리) | `DM3` `DM7` `TF` `CL_QL` `Rivage` | 가짜 믹서 테스트만 |
| Allen & Heath dLive / Avantis | MIDI over TCP | 51325 (TLS 51327) | 공식 문서 | `dLive`, `Avantis` | 가짜 믹서 테스트만 |
| Allen & Heath SQ / Qu-5/6/7 / CQ | MIDI(NRPN) over TCP | 51325 | 공식 문서 | `SQ`, `Qu`, `CQ` | 가짜 믹서 테스트만 |
| Soundcraft Ui12 / Ui16 / Ui24R | WebSocket 텍스트 | 80 | 반공개 | `Ui` | 가짜 믹서 테스트만 |
| DiGiCo SD / Quantum | Generic OSC (콘솔에서 주소 직접 정의) | 사용자 설정 | 공식 기능 | `GENERIC_OSC` | 콘솔 설정 필요 |
| 기타 OSC 장비 (RCF M-18, QLab 등) | OSC | 설정 | - | `GENERIC_OSC` | 설정으로 연결 |
| Soundcraft Si / Vi | HiQnet (바이너리) / TCP | 3804 | Harman 서드파티 문서 | 없음 | 3단계 |
| PreSonus StudioLive Series III | UCNET / TCP+UDP | 53000 | 비공개 (역분석 자료만) | 없음 | 3단계 |
| Midas HD96, Midas PRO | 공개 네트워크 프로토콜 없음 (MIDI) | - | - | 없음 | MIDI 브리지 검토 |
| Avid S6L, SSL Live, Mackie DL, Roland M | 비공개 또는 제한적 | - | - | 없음 | 수요 있을 때 조사 |

"가짜 믹서 테스트"는 로컬 소켓에 띄운 가짜 믹서가 받은 바이트가 프로토콜 문서와 같은지
확인한 것이다(`tests/test_consoles.py`). 실제 콘솔에서 값이 바뀌는지는 확인하지 않았다.

## 2. 구조 (consoles/)

```
base.py          공통 베이스: asyncio UDP/TCP 전송, 자동 재접속, keepalive, 연결상태 알림, 메타데이터
osc.py           의존성 없는 OSC 인코더/디코더
faderlaw.py      UI 0~1 <-> dB 공통 곡선 (0.75 = 0 dB)
behringer_wing.py, behringer_x32.py (X32/M32 + X Air/MR)
yamaha_rcp.py    Yamaha 전 기종 (모델별 프로파일)
allenheath.py    dLive/Avantis, SQ/Qu/CQ
soundcraft_ui.py
generic.py       Generic OSC, 미지원 기종 안내용 드라이버
```

### 이번에 고친 기존 문제
- **WING**: 이벤트 루프 안의 `time.sleep` 제거, `_sync_loop` 스레드와 메타데이터 조회가 같은 소켓의
  `recvfrom` 을 빼앗던 문제 제거(수신은 콜백 한 곳), 하드코딩된 스냅샷 이름을 `hub_config.json` 으로 이동.
- **X32 / XR18**: 임의 포트로 보내고 10023/10024 에서 듣고 있어서 믹서 답장(씬 이름, 페이더 피드백)이
  들어오지 않았다. 같은 소켓으로 송수신하도록 수정. 씬 이름 경로(`/-show/showfile/scene/NNN/name`),
  씬 리콜(`/-action/goscene`), X Air 스냅샷 리콜(`/-snap/load`)도 수정.
- **DM3**: 이벤트 루프에서 블로킹 TCP connect(최대 2초) -> 비동기 + 자동 재접속. 콘솔 NOTIFY 로 피드백 수신.
- **allenheath_dlive.py / allenheath_sq.py**: 클래스 없이 함수 조각만 있던 파일을 실제 드라이버로 교체.
- **미지원 기종 선택 시 WING 으로 대체하던 동작** 제거. 엉뚱한 장비에 WING 패킷을 보내지 않고 UI 에 안내.
- `update_hub_data` 저장 시 다른 키를 지우던 문제 수정 (`console_options` 보존).

### 웹 UI 에 추가된 최소 변경 (app.js / index.html)
- 기종 목록을 서버 레지스트리와 맞춤 (Avantis, CQ, M32, MR, Soundcraft Ui, Generic OSC 추가, 미지원 표시).
- 스냅샷 드롭다운(`snap-select`)이 비어 있던 문제: 메타데이터의 스냅샷 목록으로 채움.
- 콘솔에서 바뀐 페이더/뮤트 값을 UI 에 반영 (피드백), 상단에 콘솔 연결 상태 표시.

## 3. 기종별 설정 (`hub_config.json` → `console_options`)

```json
"console_options": {
  "WING": { "snapshot_names": ["260903 SNAP", "260903 SNAP3", "260903 SNAP2"] },
  "SQ":   { "midi_channel": 1 },
  "Ui":   { "show": "Default", "snapshot_names": ["Intro", "Talk"] },
  "GENERIC_OSC": { "fader": "/ch/{n}/fader", "fader_type": "norm", "mute": "/ch/{n}/mute",
                   "recall": "/scene/recall", "paths": {"main": "/main", "dca": "/dca/{n}"} }
}
```

- WING `snapshot_names` 는 콘솔 라이브러리 순서와 같아야 한다 (NEXT/PREV 로 상대 이동하기 때문).
  `subscribe: true` 를 주면 `/*s` 구독으로 페이더/뮤트 피드백을 받지만, 문서상 구독은 마지막 요청자 하나에게만
  가므로 WING Edit 등과 충돌할 수 있어 기본은 꺼 두었다.
- A&H 의 `midi_channel` 은 콘솔 Utility > Control > MIDI 의 채널과 같아야 한다.
- Yamaha 는 `stereo_path`(기본 `St`), `inputs`, `scenes` 등을 덮어쓸 수 있다.

## 4. 실기에서 확인할 것 (미검증 목록)

| 항목 | 확인 방법 |
|---|---|
| WING: 새 비동기 구조에서 리콜/페이더/뮤트가 예전과 같은지 | 이번 PR 을 받아 WING 으로 기존 매크로 실행 |
| WING: 페이더 곡선 | 0 dB(0.75) 위는 예전과 같고, 그 아래는 X32 곡선으로 바뀌었다(-10 dB 가 0.5) |
| Yamaha: 기종별 씬 명령 (`scene_a` vs `MIXER:Lib/Scene`), 스테레오 경로 `St` | 콘솔 응답 로그의 `OK` / `ERROR` |
| A&H dLive: 7비트 레벨 표 근사 (0 dB=0x6B, -20 dB=0x43, +10=0x7F 기준 dB당 2스텝) | 콘솔 페이더 표시와 비교 |
| A&H SQ: DCA/메인 레벨 NRPN 주소 (4F 20.., 4F 00) | SQ MIDI Protocol 문서 표와 대조 |
| Soundcraft Ui: WebSocket 경로, `LOADSNAPSHOT` 문법 | Ui 실기 |
| X32/XR: 씬 이름/리콜 경로 | X32-Edit 와 동시에 열어 비교 |

## 5. 로드맵 (우선순위)

1. **지금 (이 PR)**: 공통 베이스 + Behringer/Midas, Yamaha, A&H, Soundcraft Ui, Generic OSC.
   국내 교회·공연장에서 많이 쓰는 기종(X32/M32, WING, TF/DM3/CL/QL, SQ/Qu)이 여기 다 들어간다.
2. **다음**: 실기 피드백 반영. 특히 Yamaha 씬 이름 읽기, A&H 채널 이름 읽기(SysEx get), X32/WING 채널 이름을
   뱅크 이름에 반영. 미터(레벨 표시)는 프로토콜마다 방식이 달라 별도 과제.
3. **그다음**: Soundcraft Si/Vi(HiQnet), PreSonus StudioLive III(UCNET, 역분석 자료 기반) 드라이버.
4. **탈출구**: 라즈베리파이에 USB-MIDI 를 붙여 MIDI 프로그램 체인지로 씬 리콜만 하는 범용 MIDI 드라이버.
   Midas PRO/HD96, Avid 등 네트워크 프로토콜이 닫힌 콘솔도 씬 리콜은 대부분 MIDI 로 된다.

## 참고 자료
- WING Remote Protocols (Music Tribe), X AIR Remote Control Protocol (Music Tribe)
- Patrick-Gilles Maillot, X32 OSC 문서
- Yamaha DM3 OSC spec, yamaha-rcp-docs (BrenekH), Companion yamaha-rcp 모듈
- Allen & Heath: dLive MIDI Over TCP Protocol V1.9, SQ MIDI Protocol Issue 5, Qu-5/6/7 MIDI Protocol Issue 2
- fmalcher/soundcraft-ui (Soundcraft Ui 프로토콜)
- DiGiCo "Generic OSC control" 발표 (2018)
- Jon Skeet, DigiMixer 프로토콜 정리 (Mackie DL, PreSonus, Qu/CQ 의 TCP+UDP 구조)

## 6. 믹서 화면 (`mixer.html`)

두 화면으로 되어 있고, 허브의 "음향 콘솔 메뉴" 탭에도 같은 화면이 들어간다(`mixer.html?embed=1`).

**콘솔**: 채널 스트립(게인/트림, EQ·다이내믹스 미니 그래프, 센드, 팬, MUTE, 페이더, 미터)과 오른쪽 고정 메인 페이더.
- 위쪽 버스 줄에서 BUS 를 고르면 채널 페이더가 그 버스로 보내는 양(센드)을, 오른쪽 페이더가 그 버스 마스터를 조절한다.
- 페이더와 노브는 누른 위치로 튀지 않고 끈 만큼만 움직인다.
- 채널 색은 콘솔에 지정된 색(X32/X Air, WING)을 쓰고, 없으면 채널 이름(드럼, 베이스, 보컬 등)으로 정한다.
- EQ·다이내믹스 그래프는 값으로 계산한 참고용 곡선이다. 콘솔에 없는 기능은 표시하지 않는다.
- SOLO 는 아직 어느 드라이버에도 없어 버튼을 두지 않았다.

**채널 상세**: SEL, 채널 이름, 미니 그래프를 누르면 열린다.

메인 화면과 별개 페이지라 `http://<허브IP>:8080/mixer.html` 로 연다. 채널 레일(이름·미터·페이더 위치·뮤트)에서
채널을 고르면 입력 / 게이트 / 컴프레서 / EQ(곡선을 끌어서 조절) / 버스 센드 / 팬·페이더·뮤트를 보여 준다.
콘솔에서 값이 실제로 돌아온 컨트롤만 표시하므로, 기종에 없는 기능은 '제공되지 않습니다'로 나온다.

| 기종 | 상세 파라미터 | 레벨 미터 | 상태 |
|---|---|---|---|
| WING | 트림, 위상, HPF, 4밴드 EQ, 게이트, 컴프, 팬, 센드 16, 이름 | 없음 (네이티브 바이너리 프로토콜 필요, 다음 단계) | 실기 미검증. 입력 게인/팬텀은 채널이 아니라 소스(io) 쪽 파라미터라 아직 미노출 |
| X32 / M32 | 게인·+48V(로컬 입력 1:1 라우팅 가정), 트림, 위상, HPF, 4밴드 EQ, 게이트, 컴프, 팬, 센드 16, 이름 | `/meters/1` 입력 32 | 가짜 믹서 테스트만 |
| X Air / MR | 위와 같음, 센드 6 | `/meters/1` 입력 16 (블롭 구조 확인 필요) | 가짜 믹서 테스트만 |
| Yamaha (RCP) | 이름, 팬, HPF/EQ/게이트/컴프 On, 센드(Mix) 레벨·On | 없음 (RCP 에 미터 없음) | 미검증. EQ 수치·다이내믹스 수치는 단위 확인 후 추가 |
| A&H, Soundcraft Ui, Generic OSC | 페이더, 뮤트 | 없음 | 공식 프로토콜 범위만 |

WebSocket 메시지는 `mixer_api.py` 상단 주석 참고. 서버에는 `elif c_type.startswith("mixer_")` 한 줄만 추가했다.
