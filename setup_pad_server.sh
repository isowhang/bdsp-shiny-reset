#!/bin/bash
# [Pi] 블루투스 컨트롤러 서버만 켜는 설정 (홈서버 분리 구조, 한 번만 실행)
# 매크로/웹 모니터는 홈서버에서 돈다. 예전 bdsp-macro/bdsp-web 은 지우지 않고 끄기만 한다.
set -e
U="$(whoami)"
H="$HOME"
[ -s "$H/bdsp_pad_token.txt" ] || { echo "$H/bdsp_pad_token.txt 가 없어요 (홈서버와 같은 비밀값)"; exit 1; }
chmod 600 "$H/bdsp_pad_token.txt"

echo "1) 예전 매크로/웹 모니터 끄기 (되돌릴 수 있게 삭제는 안 함)..."
sudo systemctl stop bdsp-macro 2>/dev/null || true
sudo systemctl disable --now bdsp-web 2>/dev/null || true

echo "2) 컨트롤러 서버 등록..."
sudo tee /etc/systemd/system/bdsp-pad.service > /dev/null <<UNIT
[Unit]
Description=BDSP Switch controller server (NXBT)
After=bluetooth.service network-online.target

[Service]
Type=simple
WorkingDirectory=$H
Environment=SUDO_USER=$U
Environment=PYTHONUNBUFFERED=1
ExecStartPre=-/usr/bin/pkill -f nxbt
ExecStart=$H/nxbt_env/bin/python $H/pad_server.py
KillSignal=SIGTERM
KillMode=mixed
TimeoutStopSec=15
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now bdsp-pad
echo "완료. 로그: journalctl -u bdsp-pad -f"
