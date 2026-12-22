#!/bin/bash
# [라즈베리파이 등 다른 기기] 기기 상태 서버(sysinfo.py, 포트 8092)를 켜고 부팅할 때 자동 실행 (sudo 필요 없음)
# 사용법: sysinfo.py 와 같은 폴더에서  bash setup_sysinfo.sh
set -e
D="$(cd "$(dirname "$0")" && pwd)"
CMD="python3 $D/sysinfo.py >/dev/null 2>&1"
{ crontab -l 2>/dev/null | grep -v 'sysinfo.py' || true; echo "@reboot $CMD"; } | crontab -
pkill -u "$(whoami)" -f "$D/sysinfo.py" 2>/dev/null || true
nohup python3 "$D/sysinfo.py" >/dev/null 2>&1 &
sleep 1
curl -s http://localhost:8092/sysinfo | head -c 300; echo
echo "완료. 홈서버 웹의 🌡️ 기기 탭에 이 기기가 나와요."
