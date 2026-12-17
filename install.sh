#!/usr/bin/env bash
# =============================================================================
# AVL 허브 원클릭 설치 스크립트 (Raspberry Pi OS Bookworm / Trixie, 64-bit)
#
#   새 파이에서:
#     curl -fsSL https://raw.githubusercontent.com/junwoo6579/avl-hub/main/install.sh | bash
#
#   옵션 (curl ... | bash -s -- --token 1234 처럼 넘김):
#     --dir DIR          설치 위치 (기본: ~/avl-hub)
#     --branch NAME      받을 브랜치 (기본: main)
#     --config FILE      백업해 둔 hub_config.json 복원
#     --token TOKEN      웹소켓 접속 토큰(AVL_HUB_TOKEN) 설정 (안 주면 처음 설치 때 자동 생성)
#     --no-token         토큰 없이 운영 (같은 네트워크의 누구나 제어 가능, 시험용으로만)
#     --llm-url URL      자연어 명령용 LLM 서버 주소(AVL_LLM_URL) 설정
#     --llm-api NAME     ollama | openai (AVL_LLM_API)
#     --llm-model NAME   LLM 모델 이름 (AVL_LLM_MODEL, 기본 qwen3:4b)
#     --with-ollama      이 기기에 Ollama 를 설치하고 본체 안(127.0.0.1)에서만 열리게 묶음
#                        (--llm-url 을 안 주면 http://127.0.0.1:11434 로 자동 설정)
#     --llm-gguf FILE    인터넷 없이 GGUF 모델 파일을 --llm-model 이름으로 등록 (--with-ollama 와 함께)
#     --no-kiosk         터치 패널(키오스크) 자동 실행은 설치하지 않음
#     --no-reboot-hint   끝날 때 재부팅 안내 생략
#
#   여러 번 실행해도 안전합니다. 다시 실행하면 코드 업데이트 + 설정 재적용만 합니다.
# =============================================================================
set -euo pipefail

REPO_URL="https://github.com/junwoo6579/avl-hub.git"
BRANCH="main"
CONFIG_SRC=""
TOKEN=""
NO_TOKEN=0
LLM_URL=""
LLM_API=""
LLM_MODEL=""
WITH_OLLAMA=0
LLM_GGUF=""
INSTALL_KIOSK=1
REBOOT_HINT=1
ENV_FILE="/etc/avl-hub.env"

# sudo 로 실행했어도 실제 사용자 기준으로 설치
if [ "$(id -u)" -eq 0 ]; then
    RUN_USER="${SUDO_USER:-}"
    if [ -z "$RUN_USER" ] || [ "$RUN_USER" = "root" ]; then
        echo "[!] root 로 직접 실행하지 말고, 일반 사용자로 실행하세요: bash install.sh" >&2
        exit 1
    fi
else
    RUN_USER="$(id -un)"
fi
RUN_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
INSTALL_DIR="$RUN_HOME/avl-hub"

while [ $# -gt 0 ]; do
    case "$1" in
        --dir)        INSTALL_DIR="$2"; shift 2 ;;
        --branch)     BRANCH="$2"; shift 2 ;;
        --config)     CONFIG_SRC="$2"; shift 2 ;;
        --token)      TOKEN="$2"; shift 2 ;;
        --no-token)   NO_TOKEN=1; shift ;;
        --llm-url)    LLM_URL="$2"; shift 2 ;;
        --llm-api)    LLM_API="$2"; shift 2 ;;
        --llm-model)  LLM_MODEL="$2"; shift 2 ;;
        --with-ollama) WITH_OLLAMA=1; shift ;;
        --llm-gguf)   LLM_GGUF="$2"; shift 2 ;;
        --no-kiosk)   INSTALL_KIOSK=0; shift ;;
        --no-reboot-hint) REBOOT_HINT=0; shift ;;
        -h|--help)    sed -n '2,24p' "$0" 2>/dev/null || true; exit 0 ;;
        *) echo "[!] 알 수 없는 옵션: $1" >&2; exit 1 ;;
    esac
done

if [ -n "$LLM_GGUF" ]; then
    [ "$WITH_OLLAMA" -eq 1 ] || { echo "[!] --llm-gguf 는 --with-ollama 와 함께 써야 합니다" >&2; exit 1; }
    [ -n "$LLM_MODEL" ] || { echo "[!] --llm-gguf 에는 등록할 이름(--llm-model)이 필요합니다" >&2; exit 1; }
    LLM_GGUF="$(readlink -f "$LLM_GGUF")"
    [ -f "$LLM_GGUF" ] || { echo "[!] GGUF 파일이 없습니다: $LLM_GGUF" >&2; exit 1; }
fi
if [ "$WITH_OLLAMA" -eq 1 ]; then
    [ -n "$LLM_URL" ] || LLM_URL="http://127.0.0.1:11434"
    [ -n "$LLM_API" ] || LLM_API="ollama"
fi

if [ -n "$CONFIG_SRC" ]; then
    CONFIG_SRC="$(readlink -f "$CONFIG_SRC")"
    [ -f "$CONFIG_SRC" ] || { echo "[!] 설정 파일이 없습니다: $CONFIG_SRC" >&2; exit 1; }
    python3 -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' "$CONFIG_SRC" \
        || { echo "[!] $CONFIG_SRC 가 올바른 JSON 이 아닙니다" >&2; exit 1; }
fi

SUDO=""
[ "$(id -u)" -ne 0 ] && SUDO="sudo"
as_user() { if [ "$(id -u)" -eq 0 ]; then sudo -u "$RUN_USER" -H "$@"; else "$@"; fi; }
step() { echo; echo "=== $* ==="; }

# -----------------------------------------------------------------------------
step "1/6 패키지 설치"
$SUDO apt-get update
$SUDO apt-get install -y git python3 python3-venv python3-pip curl iputils-ping
if [ "$INSTALL_KIOSK" -eq 1 ]; then
    $SUDO apt-get install -y cage fonts-noto-cjk
    # Trixie 는 chromium, Bookworm 은 chromium-browser 패키지
    if ! command -v chromium >/dev/null 2>&1 && ! command -v chromium-browser >/dev/null 2>&1; then
        $SUDO apt-get install -y chromium || $SUDO apt-get install -y chromium-browser
    fi
fi

# 시리얼(PTZ RS-232/485), 화면, 터치 입력 권한
for g in dialout video render input; do
    getent group "$g" >/dev/null && $SUDO usermod -aG "$g" "$RUN_USER"
done

# -----------------------------------------------------------------------------
step "2/6 코드 받기/업데이트 → $INSTALL_DIR"
BACKUP_DIR="$RUN_HOME/avl-hub-backups"
as_user mkdir -p "$BACKUP_DIR"

if [ -d "$INSTALL_DIR/.git" ]; then
    cd "$INSTALL_DIR"
    SAVED_CFG=""
    if [ -f hub_config.json ]; then
        SAVED_CFG="$BACKUP_DIR/hub_config.$(date +%Y%m%d-%H%M%S).json"
        as_user cp hub_config.json "$SAVED_CFG"
        echo "[*] 현재 설정 백업: $SAVED_CFG"
        # 예전 버전은 hub_config.json 이 저장소에 있었으므로, pull 을 막지 않도록 잠시 되돌린 뒤 아래에서 백업본으로 복원
        as_user git checkout -- hub_config.json 2>/dev/null || true
    fi
    as_user git fetch origin "$BRANCH"
    as_user git checkout "$BRANCH"
    as_user git merge --ff-only "origin/$BRANCH" || {
        echo "[!] 로컬 변경 때문에 업데이트를 못 했습니다. 'git -C $INSTALL_DIR status' 로 확인하세요." >&2
    }
    [ -n "$SAVED_CFG" ] && as_user cp "$SAVED_CFG" hub_config.json
else
    if [ -e "$INSTALL_DIR" ]; then
        echo "[!] $INSTALL_DIR 가 이미 있지만 git 저장소가 아닙니다. 옮기거나 --dir 로 다른 위치를 지정하세요." >&2
        exit 1
    fi
    as_user git clone --branch "$BRANCH" "$REPO_URL" "$INSTALL_DIR"
    cd "$INSTALL_DIR"
fi

if [ -n "$CONFIG_SRC" ]; then
    if [ -f hub_config.json ] && ! cmp -s "$CONFIG_SRC" hub_config.json; then
        as_user cp hub_config.json "$BACKUP_DIR/hub_config.before-restore.$(date +%Y%m%d-%H%M%S).json"
    fi
    $SUDO cp "$CONFIG_SRC" hub_config.json
    $SUDO chown "$RUN_USER:" hub_config.json
    echo "[*] 설정 복원: $CONFIG_SRC → $INSTALL_DIR/hub_config.json"
fi
chmod +x run_chrome.sh start_kiosk.sh install.sh make_blank_cursor.py 2>/dev/null || true

# -----------------------------------------------------------------------------
step "3/6 파이썬 가상환경 + 라이브러리"
[ -x .venv/bin/python ] || as_user python3 -m venv .venv
as_user .venv/bin/pip install --upgrade pip
as_user .venv/bin/pip install -r requirements.txt

# -----------------------------------------------------------------------------
step "4/6 환경 설정 파일 ($ENV_FILE)"
if [ ! -f "$ENV_FILE" ]; then
    $SUDO tee "$ENV_FILE" >/dev/null <<'EOF'
# AVL 허브 환경 설정. 수정 후: sudo systemctl restart avl-hub avl-kiosk
# 웹소켓 접속 토큰. 설치 때 자동 생성되며, 비우면 인증 없이 동작(권장하지 않음)
AVL_HUB_TOKEN=
# 자연어 명령용 LLM 서버 (비우면 내장 규칙 파서만 사용)
AVL_LLM_URL=
AVL_LLM_API=ollama
AVL_LLM_MODEL=qwen3:4b
# 생각 모드: 비우면 자동(qwen3 계열만 끔), false/true 로 직접 지정
AVL_LLM_THINK=
# 모델을 메모리에 올려 둘 시간(-1 = 계속)
AVL_LLM_KEEP_ALIVE=-1
# 자연어 명령 기록 폴더(비우면 ~/.avl-hub/logs)
AVL_AUDIT_DIR=
EOF
    $SUDO chmod 600 "$ENV_FILE"
fi
set_env() {
    local key="$1" val="$2"
    [ -z "$val" ] && return 0
    if $SUDO grep -q "^${key}=" "$ENV_FILE"; then
        $SUDO sed -i "s|^${key}=.*|${key}=${val//|/\\|}|" "$ENV_FILE"
    else
        echo "${key}=${val}" | $SUDO tee -a "$ENV_FILE" >/dev/null
    fi
}
set_env AVL_HUB_TOKEN "$TOKEN"
# 토큰이 비어 있으면 자동 생성 (공공기관 보안성 검토 대비: 기본값을 '인증 켬'으로)
CUR_TOKEN="$($SUDO grep '^AVL_HUB_TOKEN=' "$ENV_FILE" | head -n1 | cut -d= -f2-)"
if [ -z "$CUR_TOKEN" ] && [ "$NO_TOKEN" -eq 0 ]; then
    CUR_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(8))')"
    set_env AVL_HUB_TOKEN "$CUR_TOKEN"
    echo "[*] 접속 토큰을 새로 만들었습니다. 태블릿·노트북은 아래 주소로 한 번 접속하면 기억합니다."
fi
set_env AVL_LLM_URL "$LLM_URL"
set_env AVL_LLM_API "$LLM_API"
set_env AVL_LLM_MODEL "$LLM_MODEL"

# -----------------------------------------------------------------------------
if [ "$WITH_OLLAMA" -eq 1 ]; then
    step "4-1 본체 내장 AI (Ollama, 127.0.0.1 전용)"
    if ! command -v ollama >/dev/null 2>&1; then
        # 공식 설치 스크립트 (출고 전 공장에서 실행. 현장 폐쇄망에서는 미리 설치된 이미지를 사용)
        curl -fsSL https://ollama.com/install.sh | $SUDO sh
    fi
    # 외부에서 11434 포트로 접속하지 못하도록 본체 안에서만 연다
    $SUDO mkdir -p /etc/systemd/system/ollama.service.d
    $SUDO tee /etc/systemd/system/ollama.service.d/avl-local.conf >/dev/null <<'OLLAMA_EOF'
[Service]
Environment="OLLAMA_HOST=127.0.0.1:11434"
OLLAMA_EOF
    $SUDO systemctl daemon-reload
    $SUDO systemctl enable ollama.service
    $SUDO systemctl restart ollama.service
    for _ in $(seq 1 30); do ollama list >/dev/null 2>&1 && break; sleep 1; done
    MODEL_NAME="${LLM_MODEL:-qwen3:4b}"
    if [ -n "$LLM_GGUF" ]; then
        # 인터넷 없이 파일로 등록 (예: 직접 변환한 국산 모델)
        MF="$(mktemp)"
        echo "FROM $LLM_GGUF" > "$MF"
        ollama create "$MODEL_NAME" -f "$MF"
        rm -f "$MF"
    elif ! ollama list 2>/dev/null | awk 'NR>1{print $1}' | grep -qx "$MODEL_NAME"; then
        ollama pull "$MODEL_NAME" || echo "[!] 모델을 받지 못했습니다. 인터넷 연결을 확인하거나 --llm-gguf 로 파일을 등록하세요."
    fi
    echo "[*] Ollama $(ollama --version 2>/dev/null | awk '{print $NF}') / 모델 $MODEL_NAME / 127.0.0.1:11434 전용"
fi

# -----------------------------------------------------------------------------
step "5/6 허브 서버 서비스 (avl-hub.service)"
$SUDO tee /etc/systemd/system/avl-hub.service >/dev/null <<EOF
[Unit]
Description=AVL Hub server
After=network-online.target ollama.service
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$INSTALL_DIR
EnvironmentFile=-$ENV_FILE
Environment=PYTHONUNBUFFERED=1
ExecStart=$INSTALL_DIR/.venv/bin/python $INSTALL_DIR/server.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

# -----------------------------------------------------------------------------
if [ "$INSTALL_KIOSK" -eq 1 ]; then
    step "6/6 터치 패널 키오스크 (avl-kiosk.service, tty1 에서 cage + chromium)"
    # 터치 화면에 마우스 커서가 보이지 않도록 투명 커서 테마 설치
    CURSOR_DIR="/usr/local/share/avl-hub/cursors"
    $SUDO python3 "$INSTALL_DIR/make_blank_cursor.py" "$CURSOR_DIR"
    $SUDO tee /etc/systemd/system/avl-kiosk.service >/dev/null <<EOF
[Unit]
Description=AVL Hub touch panel kiosk
After=systemd-user-sessions.service plymouth-quit-wait.service avl-hub.service
Wants=avl-hub.service
Conflicts=getty@tty1.service
After=getty@tty1.service

[Service]
User=$RUN_USER
PAMName=login
TTYPath=/dev/tty1
TTYReset=yes
TTYVHangup=yes
UtmpIdentifier=tty1
UtmpMode=user
StandardInput=tty-fail
StandardOutput=journal
StandardError=journal
EnvironmentFile=-$ENV_FILE
Environment=XCURSOR_PATH=$CURSOR_DIR
Environment=XCURSOR_THEME=avl-blank
ExecStart=/usr/bin/cage -s -m last -- $INSTALL_DIR/run_chrome.sh
Restart=always
RestartSec=3

[Install]
WantedBy=graphical.target
EOF
    # 데스크톱 이미지라면 기존 로그인 화면(lightdm 등)이 tty 를 차지하지 않게 끈다
    if systemctl is-enabled display-manager.service >/dev/null 2>&1; then
        echo "[*] 기존 데스크톱 로그인 화면을 끄고 키오스크로 부팅하도록 바꿉니다"
        $SUDO systemctl disable display-manager.service || true
    fi
    $SUDO systemctl set-default graphical.target
    $SUDO systemctl disable getty@tty1.service 2>/dev/null || true
else
    step "6/6 키오스크 생략 (--no-kiosk)"
fi

$SUDO systemctl daemon-reload
$SUDO systemctl enable avl-hub.service
$SUDO systemctl restart avl-hub.service
if [ "$INSTALL_KIOSK" -eq 1 ]; then
    $SUDO systemctl enable avl-kiosk.service
    # 이미 떠 있는 키오스크는 바뀐 설정으로 다시 띄움 (처음 설치 때는 재부팅 시 시작)
    if systemctl is-active --quiet avl-kiosk.service; then
        $SUDO systemctl restart avl-kiosk.service
    fi
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
echo "=================================================================="
echo " 설치 완료"
TOKEN_QS=""
[ -n "${CUR_TOKEN:-}" ] && TOKEN_QS="?token=${CUR_TOKEN}"
echo "  관리자 화면:  http://${IP:-<파이IP>}:8080/index.html${TOKEN_QS}"
echo "  터치 패널:    http://${IP:-<파이IP>}:8080/panel.html${TOKEN_QS}"
[ -z "$TOKEN_QS" ] && echo "  [!] 접속 토큰이 없습니다. 같은 네트워크의 누구나 제어할 수 있습니다."
echo "  서버 상태:    sudo systemctl status avl-hub"
echo "  서버 로그:    journalctl -u avl-hub -f"
echo "  설정 백업 폴더: $BACKUP_DIR"
echo "  환경 설정:    sudo nano $ENV_FILE"
echo "=================================================================="
if [ "$INSTALL_KIOSK" -eq 1 ] && [ "$REBOOT_HINT" -eq 1 ]; then
    echo " 터치 패널은 재부팅 후 자동으로 뜹니다:  sudo reboot"
fi
