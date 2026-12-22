#!/bin/bash
# [홈서버] 화면 인식 매크로 + 웹 모니터 설정 (한 번만 실행)
# 사용법: ./setup_homeserver.sh http://<Pi 주소>:8090
set -e
PAD_URL="${1:?Pi 컨트롤러 서버 주소를 주세요. 예: http://192.168.0.10:8090}"
U="$(whoami)"
H="$HOME"
D="$H/bdsp"          # 코드 위치
[ -s "$H/bdsp_pad_token.txt" ] || { echo "$H/bdsp_pad_token.txt 가 없어요"; exit 1; }
chmod 600 "$H/bdsp_pad_token.txt"

echo "1) 패키지 (OpenCV, numpy, v4l-utils)..."
sudo apt-get install -y python3-opencv python3-numpy v4l-utils
sudo usermod -aG video "$U"

echo "2) 매크로 서비스..."
sudo tee /etc/systemd/system/bdsp-macro.service > /dev/null <<UNIT
[Unit]
Description=BDSP shiny reset macro (vision on server, buttons via Pi)
After=network-online.target

[Service]
Type=simple
User=$U
SupplementaryGroups=video
WorkingDirectory=$D
Environment=BDSP_PAD_URL=$PAD_URL
Environment=PYTHONUNBUFFERED=1
ExecStart=/usr/bin/python3 $D/bdsp_reset.py
KillSignal=SIGTERM
TimeoutStopSec=15
Restart=no
UNIT

echo "3) 웹 모니터 서비스..."
sudo tee /etc/systemd/system/bdsp-web.service > /dev/null <<UNIT
[Unit]
Description=BDSP web monitor
After=network-online.target

[Service]
User=$U
WorkingDirectory=$D
Environment=BDSP_PAD_URL=$PAD_URL
ExecStart=/usr/bin/python3 $D/web_monitor.py
Restart=always

[Install]
WantedBy=multi-user.target
UNIT

echo "4) 웹 모니터에 꼭 필요한 명령만 허용..."
TMP=$(mktemp)
cat > "$TMP" <<RULES
$U ALL=(root) NOPASSWD: /usr/bin/systemctl start bdsp-macro, /usr/bin/systemctl stop bdsp-macro, /usr/bin/journalctl -u bdsp-macro *
RULES
sudo visudo -cf "$TMP"
sudo install -m 440 "$TMP" /etc/sudoers.d/bdsp-web
rm -f "$TMP"

sudo systemctl daemon-reload
sudo systemctl enable --now bdsp-web
echo "완료. 휴대폰에서 http://homeserver:8080 (Tailscale)"
