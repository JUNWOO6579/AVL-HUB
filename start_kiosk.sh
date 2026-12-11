#!/bin/bash
# 수동 실행용 (SSH 등에서 키오스크를 직접 띄울 때).
# 평소에는 install.sh 가 등록한 avl-kiosk.service 가 부팅 시 자동 실행한다.
DIR="$(cd "$(dirname "$0")" && pwd)"
unset WAYLAND_DISPLAY
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
export WLR_BACKENDS=drm,libinput
export LIBSEAT_BACKEND=builtin
[ -f /etc/avl-hub.env ] && [ -r /etc/avl-hub.env ] && set -a && . /etc/avl-hub.env && set +a

exec /usr/bin/cage -s -m last -- "$DIR/run_chrome.sh"
