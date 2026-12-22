#!/usr/bin/env python3
"""Pi 쪽 컨트롤러 서버: 블루투스(NXBT) 가상 프로콘만 맡는다

홈서버의 매크로(bdsp_reset.py, BDSP_PAD_URL 설정)가 화면을 보고 판단한 뒤
여기로 "A 눌러" 같은 명령만 보낸다. 화면 인식·판정은 하지 않는다.

  GET  /state                      {"state": "connected" ...}
  POST /press      {"button","down"}  연결돼 있을 때만 누름 (아니면 409)
  POST /reconnect  {"timeout"}     {"ok": true/false}
  POST /bt-restart                 블루투스 재시작
  POST /restart  {"bt": true}      이 프로그램 재시작 (systemd 가 다시 켬. NXBT 가 굳었을 때). bt 면 블루투스도 초기화

모든 요청은 X-Pad-Token 헤더가 ~/bdsp_pad_token.txt 와 같아야 한다.
root 로 실행 (NXBT 요구). 포트 8090, 집 내부망/Tailscale 전용 (포트 포워딩 금지).
"""
import hmac
import json
import os
import signal
import threading
import time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

from bdsp_pad import NxbtController, PadError, TOKEN_HEADER, read_token

PORT = int(os.environ.get("PAD_PORT", "8090"))
USER = os.environ.get("SUDO_USER", "pi")
TOKEN_FILE = f"/home/{USER}/bdsp_pad_token.txt"
ADDR_FILE = f"/home/{USER}/bdsp_switch_addr.txt"   # 마지막으로 연결한 스위치 주소

TOKEN = read_token(TOKEN_FILE)
lock = threading.Lock()          # 버튼/재연결은 한 번에 하나씩
ctrl = None
status = {"phase": "starting"}   # 컨트롤러를 만들기 전 상태


def log(msg):
    print(msg, flush=True)


def current_state():
    if ctrl is None:
        return status["phase"]
    if status["phase"] == "pairing" and ctrl.state() != "connected":
        return "pairing"
    return ctrl.state()


def bring_up():
    """처음 연결 (예전 스위치 자동 재연결 → 안 되면 페어링 대기)"""
    global ctrl
    status["phase"] = "connecting"
    c = NxbtController(log=log, on_pairing=lambda: status.update(phase="pairing"),
                       addr_file=ADDR_FILE)
    ctrl = c
    with lock:
        ok = c.connect(first=True)
    status["phase"] = "ready"
    log("스위치와 연결됨!" if ok else "!! 처음 연결 실패. /reconnect 로 다시 시도하세요.")


def pair_again():
    """새로 페어링 (스위치에서 그립/순서 변경 화면을 열어야 함)"""
    with lock:
        status["phase"] = "pairing"
        ctrl._new_controller(reconnect=False)
        log("새 페어링 대기 중. 스위치에서 그립/순서 변경 화면을 열어 주세요.")
        ok = ctrl.wait_connected(None)
        if ok:
            ctrl._remember_switch()
        status["phase"] = "ready"
    log("스위치와 연결됨!" if ok else "!! 페어링 실패")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass   # 버튼마다 로그가 찍히면 너무 많음

    def reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authed(self):
        got = self.headers.get(TOKEN_HEADER, "")
        if not hmac.compare_digest(got, TOKEN):
            self.reply(403, {"error": "token"})
            return False
        return True

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}

    def do_GET(self):
        if not self.authed():
            return
        if self.path == "/state":
            self.reply(200, {"state": current_state()})
        else:
            self.reply(404, {"error": "not found"})

    def do_POST(self):
        if not self.authed():
            return
        data = self.body()
        if self.path == "/press":
            if ctrl is None:
                self.reply(409, {"error": "아직 연결 준비 중"})
                return
            down = float(data.get("down", 0.1))
            if not 0.03 <= down <= 2.0:
                self.reply(400, {"error": "down 범위"})
                return
            if current_state() != "connected":
                # 페어링 대기 중에는 lock 이 계속 잡혀 있으므로 기다리지 말고 바로 거절
                self.reply(409, {"error": "스위치와 연결되어 있지 않아요"})
                return
            with lock:
                try:
                    ctrl.press(data.get("button", ""), down=down)
                except PadError as e:
                    self.reply(409, {"error": str(e)})
                    return
            self.reply(200, {"ok": True})
        elif self.path == "/reconnect":
            if ctrl is None:
                self.reply(409, {"error": "아직 연결 준비 중"})
                return
            if status["phase"] in ("pairing", "connecting"):
                self.reply(200, {"ok": False, "error": "이미 연결/페어링 진행 중"})
                return
            timeout = min(float(data.get("timeout", 60)), 120)
            with lock:
                ok = ctrl.reconnect(timeout=timeout)
            self.reply(200, {"ok": ok})
        elif self.path == "/pair":
            if ctrl is None or status["phase"] == "pairing":
                self.reply(409, {"error": "이미 연결/페어링 진행 중"})
                return
            threading.Thread(target=pair_again, daemon=True).start()
            self.reply(200, {"ok": True})
        elif self.path == "/restart":
            # NXBT 가 굳어 lock 이 안 풀릴 때: 프로그램을 끝내면 systemd(Restart=on-failure)가
            # nxbt 프로세스를 정리(ExecStartPre pkill)하고 다시 켠다. lock 을 기다리지 않음
            bt = bool(data.get("bt"))
            log("!! 재시작 요청을 받았어요. " + ("블루투스를 초기화하고 " if bt else "")
                + "컨트롤러 프로그램을 다시 켭니다.")
            self.reply(200, {"ok": True})

            if bt:
                # 블루투스 초기화는 NXBT 가 정리된 뒤(다음 시작 때) 함. 지금 하면 bluetoothd 가
                # NXBT 를 기다리느라 멈추는 데 90초가 걸림 (2026-12-19 실측)
                try:
                    open(BT_RESET_FLAG, "w").close()
                except OSError as e:
                    log(f"!! 블루투스 초기화 표시 실패: {e}")
            threading.Timer(0.5, lambda: os._exit(1)).start()
        elif self.path == "/bt-restart":
            os.system("systemctl restart bluetooth")
            self.reply(200, {"ok": True})
        else:
            self.reply(404, {"error": "not found"})


def on_sigterm(*_):
    raise KeyboardInterrupt


BT_RESET_FLAG = "/run/bdsp_pad_bt_reset"   # 있으면 시작할 때 블루투스 초기화 (재부팅하면 사라짐)


def reset_bluetooth_if_asked():
    """재시작 요청에 블루투스 초기화가 들어 있었으면: 어댑터 리셋 + bluetoothd 재시작
    (systemd 의 ExecStartPre 가 예전 nxbt 를 정리한 뒤라 바로 끝남. 사람이 '블루투스 초기화' 하는 것과 같음)"""
    if not os.path.exists(BT_RESET_FLAG):
        return
    os.remove(BT_RESET_FLAG)
    log("블루투스 초기화 중 (어댑터 리셋 + 블루투스 서비스 재시작)...")
    import subprocess

    def bt_pid():
        r = subprocess.run(["systemctl", "show", "-p", "MainPID", "--value", "bluetooth"],
                           capture_output=True, text=True)
        return r.stdout.strip()
    old = bt_pid()
    t0 = time.monotonic()
    os.system("hciconfig hci0 reset >/dev/null 2>&1")
    # bt-agent 가 블루투스와 같이 재시작될 때 멈추는 데 90초씩 걸려서(2026-12-19 실측) 먼저 강제로 끔.
    # 기다리지 않고 요청만 하고, bluetoothd 가 새로 뜨는 것을 직접 확인
    os.system("systemctl kill -s KILL bt-agent >/dev/null 2>&1; systemctl --no-block restart bluetooth")
    while time.monotonic() - t0 < 30:
        time.sleep(0.5)
        pid = bt_pid()
        if pid not in ("", "0", old):
            break
    time.sleep(2)
    log(f"블루투스 초기화 끝 ({time.monotonic() - t0:.1f}초)")


def main():
    if not TOKEN:
        raise SystemExit(f"{TOKEN_FILE} 가 없어요. 홈서버와 같은 비밀값을 넣어 주세요.")
    reset_bluetooth_if_asked()
    signal.signal(signal.SIGTERM, on_sigterm)
    threading.Thread(target=bring_up, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    log(f"컨트롤러 서버 실행 중: 포트 {PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("종료")


if __name__ == "__main__":
    main()
