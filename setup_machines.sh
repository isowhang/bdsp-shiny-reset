#!/bin/bash
# [홈서버] 게임기 여러 대(스위치 여러 대 + DS 등)를 돌리기 위한 서비스 틀 설치 (한 번만 실행)
#   - bdsp-macro@<기기 id> : 기기마다 매크로 하나 (BDSP_MACHINE=<기기 id>, run_machine.py)
#   - 웹 모니터가 bdsp-macro@* 도 켜고 끌 수 있게 sudoers 추가
#   기존 bdsp-macro(첫 스위치 = main)는 그대로 둔다.
# 사용법: ./setup_machines.sh
# 기기 목록 예시: system/bdsp_machines.example.json → ~/bdsp_machines.json 으로 복사해서 고치기
set -e
U="$(whoami)"
H="$HOME"
D="$H/bdsp"

sudo tee /etc/systemd/system/bdsp-macro@.service > /dev/null <<UNIT
[Unit]
Description=BDSP shiny reset macro for machine %i
After=network-online.target

[Service]
Type=simple
User=$U
SupplementaryGroups=video dialout
WorkingDirectory=$D
Environment=BDSP_MACHINE=%i
Environment=PYTHONUNBUFFERED=1
ExecStart=/usr/bin/python3 $D/run_machine.py
KillSignal=SIGTERM
TimeoutStopSec=15
Restart=no
UNIT

TMP=$(mktemp)
cat > "$TMP" <<RULES
$U ALL=(root) NOPASSWD: /usr/bin/systemctl start bdsp-macro, /usr/bin/systemctl stop bdsp-macro, /usr/bin/journalctl -u bdsp-macro *
$U ALL=(root) NOPASSWD: /usr/bin/systemctl start bdsp-macro@*, /usr/bin/systemctl stop bdsp-macro@*, /usr/bin/journalctl -u bdsp-macro@*
RULES
sudo visudo -cf "$TMP"
sudo install -m 440 "$TMP" /etc/sudoers.d/bdsp-web
rm -f "$TMP"
sudo systemctl daemon-reload
echo "완료. ~/bdsp_machines.json 에 기기를 적으면 웹 위쪽에 기기 탭이 생겨요."
