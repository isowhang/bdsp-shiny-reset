#!/bin/bash
# 웹(휴대폰)에서 매크로를 시작/종료할 수 있게 설정하는 스크립트 (한 번만 실행)
set -e
U="$(whoami)"
H="$HOME"

echo "1) 매크로 서비스 등록..."
sudo tee /etc/systemd/system/bdsp-macro.service > /dev/null <<UNIT
[Unit]
Description=BDSP Dialga reset macro
After=bluetooth.service

[Service]
Type=simple
WorkingDirectory=$H
Environment=SUDO_USER=$U
Environment=PYTHONUNBUFFERED=1
ExecStartPre=-/usr/bin/pkill -f nxbt
ExecStart=$H/nxbt_env/bin/python $H/bdsp_reset.py
KillSignal=SIGTERM
KillMode=mixed
TimeoutStopSec=15
Restart=no
UNIT

echo "2) 웹 모니터 서비스 등록..."
sudo tee /etc/systemd/system/bdsp-web.service > /dev/null <<UNIT
[Unit]
Description=BDSP web monitor
After=network-online.target

[Service]
User=$U
ExecStart=/usr/bin/python3 $H/web_monitor.py
Restart=always

[Install]
WantedBy=multi-user.target
UNIT

echo "3) 웹 모니터에 꼭 필요한 명령만 허용..."
TMP=$(mktemp)
cat > "$TMP" <<RULES
$U ALL=(root) NOPASSWD: /usr/bin/systemctl start bdsp-macro, /usr/bin/systemctl stop bdsp-macro, /usr/bin/systemctl restart bluetooth, /usr/bin/journalctl -u bdsp-macro *
RULES
sudo visudo -cf "$TMP"
sudo install -m 440 "$TMP" /etc/sudoers.d/bdsp-web
rm -f "$TMP"

sudo systemctl daemon-reload
sudo systemctl enable bdsp-web
sudo systemctl restart bdsp-web
echo
echo "완료! 휴대폰에서 http://<파이 주소>:8080 으로 접속하세요."
