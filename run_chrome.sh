#!/bin/bash
# cage 안에서 터치 패널(panel.html)을 키오스크 모드로 띄운다
# avl-kiosk.service 가 실행하며, /etc/avl-hub.env 의 AVL_HUB_TOKEN 이 있으면 URL 에 붙인다

# Wayland 화면 인식 대기
while [ -n "$WAYLAND_DISPLAY" ] && [ ! -e "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; do
    sleep 0.1
done

# 허브 서버(HTTP 8080)가 뜰 때까지 최대 60초 대기
for _ in $(seq 1 120); do
    curl -fs -o /dev/null http://localhost:8080/panel.html && break
    sleep 0.5
done

# 이전에 비정상 종료된 크롬 잠금 파일 정리
rm -f "$HOME"/.config/chromium/Singleton*

CHROME="$(command -v chromium || command -v chromium-browser)"
URL="http://localhost:8080/panel.html"
if [ -n "$AVL_HUB_TOKEN" ]; then
    URL="$URL?token=$AVL_HUB_TOKEN"
fi

exec "$CHROME" \
    --ozone-platform=wayland \
    --no-sandbox \
    --test-type \
    --disable-gpu \
    --noerrdialogs \
    --disable-infobars \
    --no-first-run \
    --password-store=basic \
    --touch-events=enabled \
    --hide-scrollbars \
    --disable-session-crashed-bubble \
    --kiosk \
    "$URL"
