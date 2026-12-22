#!/bin/bash
# 홈서버: Loopy 캡처보드(N3DSXL·구형 3DS·DS) + USB 무선 송신기 준비 (한 번만, sudo 필요)
#   bash ~/bdsp/setup_3ds_capture.sh
# - pyusb 설치 (OpenCV 는 setup_homeserver.sh 에서 이미 설치됨)
# - 일반 계정이 보드에 접근하도록 udev 규칙 (cc3dsfs 의 51-ftd3xx.rules 와 같은 장치 목록)
set -e
sudo apt-get install -y python3-usb
sudo tee /etc/udev/rules.d/51-n3dsxl.rules >/dev/null <<'RULES'
# Loopy N3DSXL 3DS 캡처보드 (FTDI FT601)
SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="601e", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="601f", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="602a", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="602b", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="602c", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="602d", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="602f", MODE="0666"
# Loopy 구형 3DS / DS 캡처보드
SUBSYSTEM=="usb", ATTRS{idVendor}=="16d0", ATTRS{idProduct}=="06a3", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="16d0", ATTRS{idProduct}=="0647", MODE="0666"
RULES
# insideGadgets USB 무선 송신기는 /dev/ttyACM* 로 잡힘 → dialout 그룹이면 읽고 쓸 수 있음
sudo usermod -aG dialout "$USER"
sudo udevadm control --reload-rules
sudo udevadm trigger
echo "완료. 다시 로그인(또는 재부팅)해야 dialout 그룹이 적용돼요."
echo "캡처보드를 뺐다가 다시 꽂고 확인하세요:"
echo "  python3 ~/bdsp/tools/capture_3ds_test.py"
