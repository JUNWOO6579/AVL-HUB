# AVL 허브

음향(디지털 믹서), 영상(ATEM 등 스위처, PTZ 카메라), 조명을 IP로 묶어 한 화면에서 제어하는 허브입니다.
라즈베리파이에서 `server.py` 가 돌고, 관리자 화면(`index.html`)과 터치 패널(`panel.html`)을 브라우저로 엽니다.

- 관리자 화면: `http://<파이IP>:8080/index.html`
- 터치 패널: `http://<파이IP>:8080/panel.html`
- 지원 믹서: [docs/MIXERS.md](docs/MIXERS.md)

## 로그인과 회원가입

관리자 화면을 쓰려면 계정이 필요합니다. 계정은 **가입 코드**를 아는 사람만 만들 수 있습니다.

1. 가입 코드는 `install.sh` 가 끝날 때 화면에 나옵니다. 파이에서 다시 보려면 `python3 ~/avl-hub/accounts.py code`
2. `http://<파이IP>:8080/index.html` → **회원가입** → 아이디, 비밀번호(8자 이상), 가입 코드 입력
3. 다음 사람부터는 **⚙ 하드웨어 설정 → 계정 관리**에 나온 코드를 알려 주면 됩니다.
   코드를 새로 만들거나 계정을 지우는 것도 여기서 합니다. 모든 계정은 권한이 같습니다.

| 어디서 여나 | 로그인 |
|---|---|
| 허브 본체의 터치 화면(키오스크) | 필요 없음 |
| 태블릿·노트북의 관리자 화면, 터치 패널, 믹서 화면 | 기기마다 한 번. 90일 동안 안 쓰면 다시 로그인 |
| `?token=` 주소로 연 터치 패널·믹서 화면 (`--token` 설정 시) | 필요 없음 |

비밀번호를 잊었으면 파이에서 `python3 ~/avl-hub/accounts.py passwd <아이디>` 로 다시 정합니다.
계정은 `~/.avl-hub/accounts.json` 에 저장되고 비밀번호 원문은 남지 않습니다.
화면은 암호화되지 않은 HTTP 로 열리므로, 공용 Wi-Fi 가 아닌 장비 전용 네트워크에서 쓰세요.

## 장비 IP 찾기

장비 IP 를 모를 때는 관리자 화면 **⚙ 하드웨어 설정 → 🔍 장비 찾기** (PTZ 화면에서는 IP 칸 옆 **🔍 찾기**)를 누르세요.
허브와 같은 네트워크의 장비를 5~10초 동안 찾아 목록으로 보여주고, **넣기**를 누르면 IP 칸이 채워집니다 (그 다음 저장 버튼).

찾는 방법 (`discovery.py`, 장비에 제어 명령은 보내지 않고 검색 질의만 보냄):

| 장비 | 방법 |
|---|---|
| Behringer WING | UDP 2222 `WING?` |
| Behringer X32 / X Air, Midas M32 / MR | OSC `/xinfo` (UDP 10023 / 10024) |
| Blackmagic ATEM, HyperDeck, Web Presenter, NDI 장비 | mDNS (Bonjour) |
| PTZ 카메라 | Sony VISCA-IP `ENQ:network` (UDP 52380), ONVIF WS-Discovery |
| 조명 | Art-Net ArtPoll, sACN 수신 |
| Yamaha, Allen & Heath, Soundcraft Ui 등 | 같은 대역(/24) TCP 포트 확인, 웹 페이지 제목, MAC 제조사 |

장비가 다른 대역(예: 192.168.0.x vs 192.168.219.x)에 있으면 대부분 보이지 않습니다.

## ATEM 스위처 통신

ATEM 은 자체 구현(`atem_protocol.py`)으로 통신합니다. PGM 전환, PGM/PVW 상태, 세부 설정 화면의 명령을 주고받으며, GPL 라이브러리(PyATEMMax)는 제품에 넣지 않습니다.
가짜 스위처 시험은 통과했고, 실제 ATEM 에서 다시 확인해야 합니다. 문제가 있으면 비교용으로 예전 방식을 쓸 수 있습니다.

```bash
.venv/bin/pip install PyATEMMax
echo "AVL_ATEM_BACKEND=pyatemmax" | sudo tee -a /etc/avl-hub.env
sudo systemctl restart avl-hub
```

## PTZ 카메라 연결하기

관리자 화면 **카메라 메뉴**에서 카메라 IP 를 넣고 **연결 확인**을 누르세요. 카메라를 움직이지 않는 질의만 보내
맞는 포트와 전송 방식을 찾아 채워 줍니다. 그 다음 **카메라 설정 저장**을 누르면 됩니다.

| 카메라 | 포트 (UDP) | 전송 방식 |
|---|---|---|
| AVMatrix, FoMaKo, PTZOptics 등 | 1259 | VISCA raw |
| Sony 및 Sony 호환 모드 | 52381 | Sony 헤더 |

- 기종과 펌웨어에 따라 다를 수 있으니, 응답이 없으면 카메라 웹 설정의 VISCA 포트를 확인하세요.
- 조이스틱 컨트롤러(예: AVMatrix PKC 시리즈)와 허브는 같은 카메라를 함께 쓸 수 있습니다. 동시에 조작하면 나중에 온 명령을 따릅니다.
- 프리셋은 카메라 안에 저장되고, 허브 P1 은 카메라 메모리 1번입니다 (AVMatrix 컨트롤러 1번과 같음). 어느 쪽에서 저장해도 같은 번호를 덮어씁니다.
- 카메라 IP 는 고정으로 두세요. DHCP 로 바뀌면 허브와 컨트롤러가 모두 카메라를 놓칩니다.

## 라즈베리파이 새로 설치하기

### 0. (기존 파이가 있다면) 설정 백업

장비 IP, 매크로, 스케줄 등 현장에서 바꾼 값은 모두 `hub_config.json` 한 파일에 있습니다.
SD 카드를 다시 굽기 전에 이 파일만 복사해 두세요.

- SSH 가 된다면 PC 에서: `scp <사용자>@<파이IP>:~/master_hub/hub_config.json .`
  (설치 위치가 다르면 경로를 바꿔 주세요. 이 스크립트로 설치했다면 `~/avl-hub/hub_config.json`)
- 비밀번호를 잊었다면 SD 카드를 리눅스 PC 나 리더기에 꽂아 `rootfs` 파티션의
  `/home/<사용자>/master_hub/hub_config.json` 을 복사합니다. (윈도우는 `rootfs` 가 보이지 않을 수 있습니다)

### 1. Raspberry Pi Imager 로 SD 카드 굽기

1. PC 에 [Raspberry Pi Imager](https://www.raspberrypi.com/software/) 를 설치하고 실행합니다.
2. **장치**: 사용하는 파이 모델 (예: Raspberry Pi 4 / 5)
3. **운영체제**: `Raspberry Pi OS (other)` → **Raspberry Pi OS Lite (64-bit)** 권장
   (데스크톱 버전도 되지만, 설치 스크립트가 데스크톱 로그인 화면을 끄고 터치 패널로 부팅하게 바꿉니다)
4. **저장소**: SD 카드 선택 → 다음
5. **OS 커스터마이징 → 설정 편집**에서
   - 호스트 이름: 예) `avlhub` (나중에 `avlhub.local` 로 접속 가능)
   - 사용자 이름 / 비밀번호: 이번에는 꼭 메모해 두세요
   - 무선 LAN: Wi-Fi 이름, 비밀번호, 국가 `KR` (유선 LAN 을 쓰면 생략 가능)
   - 로케일: 시간대 `Asia/Seoul`, 키보드 `us`
   - **서비스 탭 → SSH 사용** 체크 (비밀번호 인증)
6. 저장 → 예 → 굽기가 끝나면 SD 카드를 파이에 꽂고 전원을 켭니다. 첫 부팅은 1~2분 걸립니다.

### 2. 설치 스크립트 실행

PC 에서 SSH 로 접속합니다.

```bash
ssh <사용자>@avlhub.local
```

파이에서 한 줄 실행:

```bash
curl -fsSL https://raw.githubusercontent.com/junwoo6579/avl-hub/main/install.sh | bash
```

백업해 둔 설정을 같이 복원하려면, 먼저 PC 에서 파일을 파이로 보낸 뒤

```bash
# PC 에서
scp hub_config.json <사용자>@avlhub.local:~/
# 파이에서
curl -fsSL https://raw.githubusercontent.com/junwoo6579/avl-hub/main/install.sh | bash -s -- --config ~/hub_config.json
```

설치가 끝나면 `sudo reboot` 로 재부팅합니다. 부팅되면 터치 화면에 패널이 자동으로 뜹니다.

### 설치 스크립트가 하는 일

1. 패키지 설치: git, python3-venv, cage(키오스크용 Wayland), chromium, 한글 폰트
2. 사용자를 `dialout`(PTZ 시리얼), `video`, `render`, `input` 그룹에 추가
3. 저장소를 `~/avl-hub` 에 받기 (이미 있으면 최신으로 업데이트, `hub_config.json` 은 유지)
4. `~/avl-hub/.venv` 가상환경에 `requirements.txt` 설치 (websockets, python-osc, pyserial. ATEM 통신은 자체 구현이라 PyATEMMax 불필요)
5. `/etc/avl-hub.env` 환경 설정 파일 생성 (토큰, LLM 주소)
6. `avl-hub.service`: 부팅 시 `server.py` 실행, 죽으면 3초 후 자동 재시작
7. `avl-kiosk.service`: 부팅 시 tty1 에서 cage + chromium 으로 `panel.html` 전체화면 (마우스 커서는 투명 커서 테마로 숨김)

여러 번 실행해도 안전합니다. **코드 업데이트도 같은 명령을 다시 실행**하면 됩니다.
업데이트할 때마다 기존 `hub_config.json` 은 `~/avl-hub-backups/` 에 날짜별로 백업됩니다.

### 옵션

`curl ... | bash -s -- <옵션>` 또는 `bash ~/avl-hub/install.sh <옵션>`

| 옵션 | 설명 |
|---|---|
| `--config FILE` | 백업한 `hub_config.json` 복원 |
| `--token TOKEN` | 로그인 없이 쓰는 기기용 접속 토큰(`AVL_HUB_TOKEN`) 설정. 터치 패널에는 자동으로 적용됨 |
| `--llm-url URL` | 자연어 명령용 LLM 서버 (예: `http://192.168.219.50:11434`) |
| `--llm-api ollama\|openai` | LLM 서버 종류 |
| `--llm-model NAME` | LLM 모델 이름 (기본 `qwen3:4b`) |
| `--with-ollama` | 이 기기에 Ollama 설치, 본체 안(127.0.0.1)에서만 열림. 자세한 내용은 [docs/LLM.md](docs/LLM.md) |
| `--llm-gguf FILE` | 인터넷 없이 GGUF 모델 파일 등록 (`--with-ollama`, `--llm-model` 과 함께) |
| `--no-kiosk` | 터치 패널 자동 실행 없이 서버만 설치 |
| `--dir DIR` | 설치 위치 (기본 `~/avl-hub`) |
| `--branch NAME` | 받을 브랜치 (기본 `main`) |

토큰이나 LLM 주소는 나중에 `sudo nano /etc/avl-hub.env` 로 고친 뒤
`sudo systemctl restart avl-hub avl-kiosk` 하면 됩니다.

### 자주 쓰는 명령

```bash
sudo systemctl status avl-hub        # 서버 상태
journalctl -u avl-hub -f             # 서버 로그 실시간
sudo systemctl restart avl-hub       # 서버 재시작
sudo systemctl restart avl-kiosk     # 터치 패널 다시 띄우기
sudo systemctl disable --now avl-kiosk   # 터치 패널 자동 실행 끄기
```

## 카메라와 스위처 세부 설정

**카메라 메뉴 → 세부 설정** (`ptz_detail.py`): 탭을 열면 카메라에서 현재 값을 읽어 오고, 바꾸면 적용된 값을 다시 확인합니다.

| 탭 | 항목 | 저장되는 곳 |
|---|---|---|
| 노출 | 노출 방식, 조리개, 셔터, 게인, 노출 보정, 게인 상한, 역광 보정, WDR, 깜빡임 방지 | 카메라 |
| 색 | 화이트밸런스, 원푸시, R/B 게인, 색온도, 채도, 색조 | 카메라 |
| 화질 | 밝기, 대비, 선명도, 노이즈 제거, 반전 | 카메라 |
| 포커스 | 자동/수동, 자동 초점 영역과 감도 | 카메라 |
| 조작, 프리셋 이름 | 방향 버튼 반대로, 기본 속도, 프리셋 이름 | 허브 (`hub_config.json`) |

기종에 없는 항목은 "카메라 미지원"으로 잠깁니다. 조리개와 셔터 숫자는 F값이나 초가 아니라 카메라의 단계 번호입니다.

**비디오 스위처 메뉴 → 세부 설정** (`atem_detail.py`, ATEM 전용, M/E 1): PVW 선택, CUT / AUTO / FTB, 전환 종류와 시간,
업스트림 키(루마, PIP), 자막 키(DSK), AUX 출력, 입력 이름. 크로마와 패턴 키의 세부 값과 스팅어는 ATEM Software Control 에서 맞춥니다.
ATEM 이 아닌 기종은 입력 선택과 허브 화면용 입력 이름만 됩니다.

장비 없이 화면을 보려면 `python3 tests/fake_devices.py` 를 켜고 카메라와 ATEM IP 를 `127.0.0.1` 로 넣으세요.
