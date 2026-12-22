#!/usr/bin/env python3
"""휴대용 게임기 버튼 장치 서버 (3DS·DS·GBA 공용)

버튼 접점에 배선한 GPIO(포토커플러/트랜지스터 경유)를 켜고 꺼서 버튼을 누른다.
홈서버의 매크로가 handheld_pad.HandheldController 로 명령을 보낸다. API 는 pad_server.py 와 같다.

  GET  /state                                 {"state": "connected"}
  POST /press  {"button": "A", "down": 0.1}   한 버튼
  POST /press  {"buttons": ["L","R","START","SELECT"], "down": 0.5}   동시 누르기

설정 ~/handheld_pins.json (BCM 번호):
  {"mode": "open_drain", "pins": {"A": 17, "B": 27, "DPAD_UP": 22, ...}}
  mode: "open_drain" = 게임기 기판 버튼 접점에 직접 (누를 때만 GND, 평소엔 끊김. 기판과 GND 공통)
        "push_pull"  = 평소에도 출력 (active_high 로 방향 지정. TX 보드 등 3.3V 입력)

모든 요청은 X-Pad-Token 헤더가 ~/bdsp_pad_token.txt 와 같아야 한다. 포트 8091 (PAD_PORT 로 변경).
  --dry-run : GPIO 없이 로그만 찍는다 (배선 전 통신 확인용)
"""
import argparse
import hmac
import json
import os
import signal
import threading
import time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

from bdsp_pad import TOKEN_HEADER, read_token
from handheld_pad import normalize

HOME = os.path.expanduser(f"~{os.environ.get('SUDO_USER', '')}")
TOKEN_FILE = os.path.join(HOME, "bdsp_pad_token.txt")
PINS_FILE = os.path.join(HOME, "handheld_pins.json")
PORT = int(os.environ.get("PAD_PORT", "8091"))
MAX_DOWN = 5.0     # 전원 버튼 길게 누르기 등을 생각해 스위치보다 길게 허용


def log(msg):
    print(msg, flush=True)


class DryRunPins:
    def __init__(self, names):
        self.names = set(names)

    def set(self, names, on):
        log(f"[dry-run] {'누름' if on else '뗌'}: {' + '.join(names)}")

    def close(self):
        pass


class GpioPins:
    """gpiozero(라즈베리파이 OS 기본)로 핀을 다룬다

    mode "push_pull" : 평소에도 핀을 계속 출력으로 둔다 (TX 보드처럼 3.3V 기기의 버튼 입력)
    mode "open_drain": 누를 때만 GND 로 끌어내리고, 뗄 때는 핀을 입력(연결 끊김)으로 돌린다.
                       게임기 기판 버튼 접점에 직접 이을 때. 기판 전압이 3.3V 와 달라도 안전한 쪽
    """

    def __init__(self, pins, active_high, mode="push_pull"):
        from gpiozero import OutputDevice
        self.OutputDevice = OutputDevice
        self.pins = pins
        self.mode = mode
        self.names = set(pins)
        if mode == "open_drain":
            self.dev = {}        # 누르는 동안만 만든다
        else:
            self.dev = {b: OutputDevice(p, active_high=active_high, initial_value=False)
                        for b, p in pins.items()}

    def set(self, names, on):
        if self.mode == "open_drain":
            for n in names:
                if on and n not in self.dev:
                    # active_high=False + 켬 = LOW 출력 (버튼 접점을 GND 로)
                    self.dev[n] = self.OutputDevice(self.pins[n], active_high=False,
                                                    initial_value=True)
                elif not on and n in self.dev:
                    self.dev.pop(n).close()      # 닫으면 핀이 입력으로 돌아감
            return
        for n in names:
            (self.dev[n].on if on else self.dev[n].off)()

    def close(self):
        for d in list(self.dev.values()):
            if self.mode != "open_drain":
                d.off()
            d.close()
        self.dev = {}


pins = None
lock = threading.Lock()


def press(names, down):
    with lock:
        try:
            pins.set(names, True)
            time.sleep(down)
        finally:
            pins.set(names, False)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authed(self):
        if not hmac.compare_digest(self.headers.get(TOKEN_HEADER, ""), TOKEN):
            self.reply(403, {"error": "token"})
            return False
        return True

    def do_GET(self):
        if not self.authed():
            return
        if self.path == "/state":
            self.reply(200, {"state": "connected", "buttons": sorted(pins.names)})
        else:
            self.reply(404, {"error": "not found"})

    def do_POST(self):
        if not self.authed():
            return
        n = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            data = {}
        if self.path != "/press":
            self.reply(404, {"error": "not found"})
            return
        names = data.get("buttons") or [data.get("button", "")]
        names = [normalize(b) for b in names]
        missing = [b for b in names if b not in pins.names]
        if missing:
            self.reply(400, {"error": f"배선 안 된 버튼: {', '.join(missing)}"})
            return
        try:
            down = float(data.get("down", 0.1))
        except (TypeError, ValueError):
            down = -1
        if not 0.03 <= down <= MAX_DOWN:
            self.reply(400, {"error": "down 범위"})
            return
        press(names, down)
        self.reply(200, {"ok": True})


def on_sigterm(*_):
    raise KeyboardInterrupt


def main():
    global pins, TOKEN
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    TOKEN = read_token(TOKEN_FILE)
    if not TOKEN:
        raise SystemExit(f"{TOKEN_FILE} 가 없어요. 홈서버와 같은 비밀값을 넣어 주세요.")
    try:
        with open(PINS_FILE) as f:
            cfg = json.load(f)
        pin_map = {normalize(k): int(v) for k, v in cfg["pins"].items()}
    except (OSError, ValueError, KeyError):
        if not args.dry_run:
            raise SystemExit(f"{PINS_FILE} 에 버튼-핀 배선표가 없어요 (파일 맨 위 설명 참고)")
        pin_map = {b: 0 for b in ("A", "B", "X", "Y", "L", "R", "START", "SELECT", "HOME",
                                  "POWER", "DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT")}
        cfg = {}
    pins = (DryRunPins(pin_map) if args.dry_run else
            GpioPins(pin_map, cfg.get("active_high", True), cfg.get("mode", "push_pull")))

    signal.signal(signal.SIGTERM, on_sigterm)
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    log(f"버튼 장치 서버 실행 중: 포트 {PORT}, 버튼 {len(pins.names)}개"
        + (" (dry-run)" if args.dry_run else ""))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("종료")
    finally:
        pins.close()


if __name__ == "__main__":
    main()
