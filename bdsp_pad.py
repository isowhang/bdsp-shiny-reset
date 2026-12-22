"""스위치 컨트롤러 입력 계층

매크로(bdsp_reset.py)는 이 모듈의 백엔드 둘 중 하나로 버튼을 누른다.
  - NxbtController : 이 컴퓨터의 블루투스로 NXBT 가상 프로콘을 직접 쓴다 (Pi 단독 모드,
                     그리고 Pi의 pad_server.py 내부)
  - RemoteController: 다른 컴퓨터(Pi)의 pad_server.py 에 HTTP로 명령을 보낸다 (홈서버 모드)

두 백엔드는 같은 메서드를 가진다:
  state()            -> "connected" / "pairing" / "connecting" / "crashed" / "unreachable" ...
  press(button, down)   연결돼 있을 때만 누름. 실패하면 PadError
  reconnect()        -> True/False  (실패하면 블루투스를 재시작하는 것까지 백엔드가 처리)

버튼 이름은 NXBT 의 Buttons 값과 같은 문자열이라 nxbt 를 import 하지 않아도 된다.
"""
import json
import os
import time
import urllib.error
import urllib.request


class Buttons:
    A = "A"
    B = "B"
    X = "X"
    Y = "Y"
    HOME = "HOME"
    PLUS = "PLUS"
    MINUS = "MINUS"
    DPAD_UP = "DPAD_UP"
    DPAD_DOWN = "DPAD_DOWN"
    DPAD_LEFT = "DPAD_LEFT"
    DPAD_RIGHT = "DPAD_RIGHT"
    L = "L"
    R = "R"
    ZL = "ZL"
    ZR = "ZR"
    CAPTURE = "CAPTURE"
    L_STICK_PRESS = "L_STICK_PRESS"
    R_STICK_PRESS = "R_STICK_PRESS"


ALL_BUTTONS = {v for k, v in vars(Buttons).items() if not k.startswith("_")}

TOKEN_HEADER = "X-Pad-Token"


class PadError(Exception):
    """버튼을 누르지 못함 (연결 끊김, Pi와 통신 불가 등)"""


def read_token(path):
    """pad_server 공유 비밀값. 비밀번호와 같으니 코드/문서/커밋에 적지 않는다"""
    try:
        with open(path) as f:
            tok = f.read().strip()
        return tok or None
    except OSError:
        return None


# ---------------------------------------------------------------- NXBT (블루투스 직접)
class NxbtController:
    """NXBT 가상 프로콘. 예전 bdsp_reset.Pad 의 연결 로직을 그대로 옮긴 것"""

    def __init__(self, log=print, should_quit=lambda: False, on_pairing=None,
                 addr_file=None):
        import nxbt          # Pi 에서만 필요
        self._nxbt = nxbt
        self.nx = nxbt.Nxbt()
        self.idx = None
        self.log = log
        self.should_quit = should_quit
        self.on_pairing = on_pairing or (lambda: None)
        # 스위치 2는 블루투스 이름이 "Nintendo Switch" 가 아닐 수 있어서 NXBT 가
        # 예전 스위치를 못 찾는다. 연결됐을 때 주소를 파일에 적어 두고 재연결에 쓴다.
        self.addr_file = addr_file

    def _saved_addr(self):
        try:
            with open(self.addr_file) as f:
                return f.read().strip() or None
        except (OSError, TypeError):
            return None

    def _remember_switch(self):
        """지금 연결된 블루투스 기기(=스위치) 주소를 저장"""
        if not self.addr_file:
            return
        try:
            import dbus
            bus = dbus.SystemBus()
            om = dbus.Interface(bus.get_object("org.bluez", "/"),
                                "org.freedesktop.DBus.ObjectManager")
            for ifs in om.GetManagedObjects().values():
                d = ifs.get("org.bluez.Device1")
                if d and bool(d.get("Connected")):
                    addr = str(d.get("Address"))
                    if addr and addr != self._saved_addr():
                        with open(self.addr_file, "w") as f:
                            f.write(addr)
                        self.log(f"  스위치 주소 저장: {addr} ({d.get('Alias')})")
                    return
        except Exception as e:
            self.log(f"  (스위치 주소 확인 실패: {e})")

    def state(self):
        if self.idx is None:
            return "connecting"
        try:
            return self.nx.state[self.idx]["state"]
        except Exception:
            return "unknown"

    def errors(self):
        try:
            return self.nx.state[self.idx].get("errors")
        except Exception:
            return None

    def wait_connected(self, timeout):
        """timeout초 안에 연결되면 True (timeout=None이면 무한 대기)"""
        deadline = None if timeout is None else time.time() + timeout
        last_report = 0.0
        while deadline is None or time.time() < deadline:
            if self.should_quit():
                return False
            st = self.state()
            if st == "connected":
                return True
            if st == "crashed":
                self.log(f"  !! 가상 컨트롤러가 멈췄어요. 오류: {self.errors()}")
                return False
            if time.time() - last_report > 10:
                err = self.errors()
                self.log(f"  ...연결 대기 중 (상태: {st}"
                         + (f", 오류: {err}" if err else "") + ")")
                last_report = time.time()
            time.sleep(0.5)
        return False

    def _new_controller(self, reconnect):
        if self.idx is not None:
            try:
                self.nx.remove_controller(self.idx)
            except Exception:
                pass
        addrs = None
        if reconnect:
            try:
                addrs = list(self.nx.get_switch_addresses() or [])
            except Exception:
                addrs = []
            saved = self._saved_addr()
            if saved and saved.upper() not in [a.upper() for a in addrs]:
                addrs.append(saved)
            if not addrs:
                return False      # 한 번도 연결한 적 없음
        self.idx = self.nx.create_controller(self._nxbt.PRO_CONTROLLER,
                                             reconnect_address=addrs)
        return True

    def connect(self, first=False, timeout=60.0):
        # 1) 예전에 연결했던 스위치에 자동으로 다시 붙기 (화면 조작 필요 없음)
        if self._new_controller(reconnect=True):
            self.log("예전에 연결한 스위치에 자동으로 연결하는 중...")
            if self.wait_connected(20 if first else timeout):
                self._remember_switch()
                return True
            self.log("  자동 연결 실패.")
        if not first:
            return False
        # 2) 처음이거나 자동 연결이 안 되면: 새로 페어링 (이때만 화면 조작 필요)
        self._new_controller(reconnect=False)
        self.on_pairing()
        self.log("새로 연결해야 해요. 스위치에서 "
                 "'설정 > 컨트롤러와 액세서리 > 그립/순서 변경' 화면을 열어 주세요.")
        ok = self.wait_connected(None)
        if ok:
            self._remember_switch()
        return ok

    def reconnect(self, timeout=60.0):
        if self.connect(timeout=timeout):
            return True
        self.log("  !! 재연결 실패. 블루투스를 재시작해요.")
        os.system("systemctl restart bluetooth")
        time.sleep(5)
        return False

    def press(self, button, down=0.1):
        if button not in ALL_BUTTONS:
            raise PadError(f"모르는 버튼: {button}")
        if self.state() != "connected":
            raise PadError("스위치와 연결되어 있지 않음")
        self.nx.press_buttons(self.idx, [button], down=down)


# ---------------------------------------------------------------- 원격 (Pi의 pad_server)
class RemoteController:
    """Pi 에서 도는 pad_server.py 에 HTTP 로 명령을 보낸다"""

    def __init__(self, url, token, timeout=3.0):
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _call(self, method, path, body=None, timeout=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={TOKEN_HEADER: self.token,
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("error", "")
            except Exception:
                msg = ""
            raise PadError(f"Pi 컨트롤러 서버 응답 {e.code} {msg}".strip())
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise PadError(f"Pi 컨트롤러 서버와 통신 실패: {e}")

    def state(self):
        try:
            return self._call("GET", "/state").get("state", "unknown")
        except PadError:
            return "unreachable"

    def press(self, button, down=0.1):
        self._call("POST", "/press", {"button": button, "down": down},
                   timeout=self.timeout + down)

    def reconnect(self, timeout=60.0):
        try:
            return bool(self._call("POST", "/reconnect", {"timeout": timeout},
                                   timeout=timeout + 15).get("ok"))
        except PadError:
            time.sleep(5)
            return False

    def pair(self):
        """Pi 에 새 페어링 시작 요청 (스위치에서 그립/순서 변경 화면 필요)"""
        self._call("POST", "/pair", {}, timeout=10)

    def restart_service(self, bt=False):
        """Pi 컨트롤러 프로그램 자체를 다시 켜 달라고 요청 (NXBT 가 굳었을 때). bt=True 면 블루투스도 초기화"""
        self._call("POST", "/restart", {"bt": bool(bt)}, timeout=10)

    def restart_bluetooth(self):
        self._call("POST", "/bt-restart", {}, timeout=20)
