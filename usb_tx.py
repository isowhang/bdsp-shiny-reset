"""insideGadgets USB Wireless TX 송신기 (서버에 USB로 꽂음 → 무선 → 게임기 안 RX 보드)

판매 페이지(shop.insidegadgets.com/product/usb-wireless-tx-transmitter)에 적힌 시리얼 프로토콜:
  버튼 상태 보내기 : 0x54, 상위 바이트, 하위 바이트
  채널 바꾸기      : 0x43, 채널(기본 0x01), 0x00
  상위 바이트: L 0x01, R 0x02, X 0x04, Y 0x08
  하위 바이트: A 0x01, B 0x02, →0x04, ←0x08, ↑0x10, ↓0x20, SELECT 0x40, START 0x80
  - 보낸 상태는 바꿀 때까지 유지되지만, 2~3초 동안 아무것도 안 오면 수신기가 뗀 것으로 본다
    → 오래 누를 때는 같은 상태를 계속 다시 보낸다
  - 보내는 사이에 20ms 는 쉬어야 상태가 어긋나지 않는다

리눅스에서 /dev/ttyACM0 같은 시리얼 장치로 보인다 (dialout 그룹 필요). pyserial 없이 termios 로 연다.
"""
import os
import termios
import threading
import time

import bdsp_pad
import platforms
from handheld_pad import BUTTONS, normalize

HIGH = {"L": 0x01, "R": 0x02, "X": 0x04, "Y": 0x08}
LOW = {"A": 0x01, "B": 0x02, "DPAD_RIGHT": 0x04, "DPAD_LEFT": 0x08,
       "DPAD_UP": 0x10, "DPAD_DOWN": 0x20, "SELECT": 0x40, "START": 0x80}
SUPPORTED = set(HIGH) | set(LOW)
GAP = 0.02          # 패킷 사이 최소 간격
REFRESH = 0.5       # 누르고 있는 동안 다시 보내는 간격 (수신기 시간 제한 2~3초보다 짧게)


def packet(buttons):
    hi = lo = 0
    for b in buttons:
        hi |= HIGH.get(b, 0)
        lo |= LOW.get(b, 0)
    return bytes([0x54, hi, lo])


class UsbTxController:
    """bdsp_pad 컨트롤러와 같은 함수: state() / press() / press_many() / reconnect()"""

    def __init__(self, platform, port="/dev/ttyACM0"):
        self.platform = platform
        self.port = port
        self.fd = None
        self.last = 0.0
        self.lock = threading.Lock()

    # ------------------------------------------------ 시리얼
    def _open(self):
        if self.fd is not None:
            return
        try:
            fd = os.open(self.port, os.O_RDWR | os.O_NOCTTY)
        except OSError as e:
            raise bdsp_pad.PadError(f"USB 송신기({self.port})를 열 수 없어요: {e}")
        attrs = termios.tcgetattr(fd)
        # raw 모드 (CDC 장치라 속도 값은 의미 없지만 115200 으로 맞춰 둠)
        attrs[0] = 0                                    # iflag
        attrs[1] = 0                                    # oflag
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[3] = 0                                    # lflag
        attrs[4] = attrs[5] = termios.B115200
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        self.fd = fd

    def _send(self, data):
        wait = self.last + GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            self._open()
            os.write(self.fd, data)
        except OSError as e:
            self.close()
            raise bdsp_pad.PadError(f"USB 송신기 전송 실패 (빠졌나요?): {e}")
        self.last = time.monotonic()

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    # ------------------------------------------------ 컨트롤러 함수
    def _check(self, button):
        b = normalize(button)
        if b not in BUTTONS[self.platform] or b not in SUPPORTED:
            raise bdsp_pad.PadError(f"USB 송신기로 {platforms.label(self.platform)}에 보낼 수 없는 버튼: {button}")
        return b

    def state(self):
        if os.path.exists(self.port):
            return "connected"
        return "unreachable"

    def press_many(self, buttons, down=0.1):
        bs = [self._check(b) for b in buttons]
        with self.lock:
            pkt = packet(bs)
            end = time.monotonic() + down
            try:
                self._send(pkt)
                while True:
                    left = end - time.monotonic()
                    if left <= 0:
                        break
                    time.sleep(min(left, REFRESH))
                    if end - time.monotonic() > 0:
                        self._send(pkt)       # 오래 누를 때 수신기 시간 제한 방지
            finally:
                try:
                    self._send(packet([]))
                except bdsp_pad.PadError:
                    pass

    def press(self, button, down=0.1):
        self.press_many([button], down)

    def set_channel(self, channel):
        """송신 채널 변경 (수신기도 같은 채널이어야 함. 판매 페이지의 절차 참고)"""
        with self.lock:
            self._send(bytes([0x43, channel & 0xFF, 0x00]))

    def reconnect(self, timeout=60.0):
        self.close()
        return self.state() == "connected"
