#!/bin/bash
# [홈서버] 가습기 제어 API 서비스 설정 (한 번만 실행)
# 미리 할 것: ~/miio venv 에 python-miio 설치, ~/humidifier.json 작성
#   {"ip": "192.168.0.41", "token": "<가습기 토큰>"}
set -e
U="$(whoami)"
H="$HOME"
D="$H/bdsp"
PY="$H/miio/bin/python"
[ -x "$PY" ] || { echo "$PY 가 없어요 (python-miio venv)"; exit 1; }
[ -s "$H/humidifier.json" ] || { echo "$H/humidifier.json 이 없어요"; exit 1; }
chmod 600 "$H/humidifier.json"

sudo tee /etc/systemd/system/home-humidifier.service > /dev/null <<UNIT
[Unit]
Description=Xiaomi humidifier control API for the home app
After=network-online.target

[Service]
User=$U
WorkingDirectory=$D
Environment=PYTHONUNBUFFERED=1
ExecStart=$PY $D/humidifier_api.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable --now home-humidifier
sleep 2
curl -s http://localhost:8081/humidifier; echo
echo "완료. 앱의 가습기 주소: http://homeserver:8081"
