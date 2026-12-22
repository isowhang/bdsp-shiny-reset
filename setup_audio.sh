#!/bin/bash
# [홈서버] 웹 화면에서 게임 소리를 듣기 위한 설정 (한 번만 실행)
# ffmpeg 설치, iso 를 audio 그룹에 추가, 웹 모니터 서비스가 오디오 장치를 쓸 수 있게 함
set -e
sudo apt-get install -y ffmpeg
sudo usermod -aG audio "$(whoami)"
sudo mkdir -p /etc/systemd/system/bdsp-web.service.d
printf '[Service]\nSupplementaryGroups=audio\n' | sudo tee /etc/systemd/system/bdsp-web.service.d/audio.conf > /dev/null
sudo systemctl daemon-reload
sudo systemctl restart bdsp-web
echo "완료. 웹 화면 오른쪽 아래 '소리 켜기' 버튼을 누르세요."
