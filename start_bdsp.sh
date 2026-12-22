#!/bin/bash
# BDSP 리셋 매크로 + 카운터 화면 실행기 (매크로는 서비스로 실행)

sudo -v || exit 1
pkill -f reset_counter.py 2>/dev/null

if systemctl is-active --quiet bdsp-macro; then
    echo "매크로가 이미 실행 중이에요. 카운터 화면만 열게요."
else
    rm -f ~/bdsp_stop ~/bdsp_quit
    sudo systemctl start bdsp-macro
    echo "매크로를 시작했어요."
fi

echo "로그 보기: journalctl -u bdsp-macro -f"
python3 ~/reset_counter.py
