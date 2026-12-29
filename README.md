# AVL 허브

음향(디지털 믹서), 영상(ATEM 등 스위처, PTZ 카메라), 조명을 IP로 묶어 한 화면에서 제어하는 허브입니다.
라즈베리파이에서 `server.py` 가 돌고, 관리자 화면(`index.html`)과 터치 패널(`panel.html`)을 브라우저로 엽니다.

- 관리자 화면: `http://<파이IP>:8080/index.html`
- 터치 패널: `http://<파이IP>:8080/panel.html`
- 지원 믹서: [docs/MIXERS.md](docs/MIXERS.md)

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
4. `~/avl-hub/.venv` 가상환경에 `requirements.txt` 설치 (websockets, python-osc, PyATEMMax, pyserial)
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
| `--token TOKEN` | 웹소켓 접속 토큰(`AVL_HUB_TOKEN`) 설정. 터치 패널에는 자동으로 적용됨 |
| `--llm-url URL` | 자연어 명령용 LLM 서버 (예: `http://192.168.219.50:11434`) |
| `--llm-api ollama\|openai` | LLM 서버 종류 |
| `--llm-model NAME` | LLM 모델 이름 (기본 `qwen3:8b`) |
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
