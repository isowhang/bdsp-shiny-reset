"""휴대용 게임기(3DS·DS·GBA) 버튼 입력 계층

휴대용 기기는 버튼 배선(GPIO → 포토커플러/트랜지스터 → 버튼 접점) 같은 하드웨어로 누른다.
스위치 때와 같은 구조로, 홈서버의 매크로는 화면만 보고 판단하고
버튼은 장치 쪽 handheld_pad_server.py 에 HTTP 로 "A 눌러" 를 보낸다.

  ctl = open_controller("3ds")          # ~/pad_3ds.json 의 url, ~/bdsp_pad_token.txt
  ctl.press("A", down=0.1)
  ctl.press_many(["L", "R", "START", "SELECT"], down=0.5)   # 소프트 리셋 같은 동시 누르기

버튼 이름은 게임기 표기(START/SELECT)를 쓴다. 스위치 이름(PLUS/MINUS)도 받아서 바꿔 준다.
"""
import json
import os

import bdsp_pad
import platforms

# 휴대용 기기에서 쓸 수 있는 버튼 (플랫폼마다 있는 것만 허용)
BUTTONS = {
    "3ds": {"A", "B", "X", "Y", "L", "R", "START", "SELECT", "HOME", "POWER",
            "DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT"},
    "ds": {"A", "B", "X", "Y", "L", "R", "START", "SELECT", "POWER",
           "DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT"},
    "gba": {"A", "B", "L", "R", "START", "SELECT", "POWER",
            "DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT"},
}
ALIASES = {"PLUS": "START", "MINUS": "SELECT"}


def normalize(button):
    b = str(button).upper()
    return ALIASES.get(b, b)


class HandheldController(bdsp_pad.RemoteController):
    """handheld_pad_server.py 에 명령을 보낸다. state()/press()/reconnect() 는 스위치용과 같음"""

    def __init__(self, platform, url, token, timeout=3.0):
        super().__init__(url, token, timeout)
        self.platform = platform

    def _check(self, button):
        b = normalize(button)
        if b not in BUTTONS[self.platform]:
            raise bdsp_pad.PadError(f"{platforms.label(self.platform)}에 없는 버튼: {button}")
        return b

    def press(self, button, down=0.1):
        super().press(self._check(button), down)

    def press_many(self, buttons, down=0.1):
        """여러 버튼을 동시에 누르고 같이 뗀다"""
        bs = [self._check(b) for b in buttons]
        self._call("POST", "/press", {"buttons": bs, "down": down},
                   timeout=self.timeout + down)

    def reconnect(self, timeout=60.0):
        # 유선 배선이라 재연결 개념이 없다. 서버가 살아 있는지만 본다
        return self.state() == "connected"


def config_path(platform, home):
    return os.path.join(home, f"pad_{platform}.json")


def open_controller(platform, home=None):
    """플랫폼 설정에 맞는 휴대용 컨트롤러. 설정 파일이 없으면 RuntimeError

    ~/pad_<플랫폼>.json 둘 중 하나:
      {"usb_tx": "/dev/ttyACM0"}          서버에 꽂은 insideGadgets USB 무선 송신기
      {"pico": "auto"}                    직접 만든 PicoDS (화면 캡처와 같은 USB, 초판 DS 기판 배선)
      {"url": "http://<장치>:8091"}       GPIO 배선 장치(handheld_pad_server.py)
    """
    home = home or os.path.expanduser("~")
    p = platforms.get(platform)
    if p["controller"] != "handheld_hw":
        raise RuntimeError(f"{p['label']}는 휴대용 하드웨어 컨트롤러를 쓰지 않아요")
    path = config_path(platform, home)
    try:
        with open(path) as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {}
    if cfg.get("pico"):
        import capture_pico
        return capture_pico.PicoController(platform, cfg["pico"])
    if cfg.get("usb_tx"):
        import usb_tx
        return usb_tx.UsbTxController(platform, cfg["usb_tx"])
    url = cfg.get("url")
    if not url:
        raise RuntimeError(f"{path} 에 버튼 장치 설정이 없어요. 예: {{\"usb_tx\": \"/dev/ttyACM0\"}} "
                           f"또는 {{\"url\": \"http://<장치>:8091\"}}")
    token = bdsp_pad.read_token(os.path.join(home, "bdsp_pad_token.txt"))
    if not token:
        raise RuntimeError("~/bdsp_pad_token.txt (버튼 장치와 같은 비밀값)가 없어요")
    return HandheldController(platform, url, token)
