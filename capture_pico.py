"""PicoDS (직접 만든 초판 DS 화면 캡처 + 버튼 장치) 서버 쪽 리더.

Raspberry Pi Pico 펌웨어(pico_ds/)가 DS 기판의 LCD 신호를 읽어 USB 가상 시리얼로 보낸다.
같은 시리얼로 버튼 명령도 보내므로, 화면 리더(PicoDS)와 버튼(PicoController)이
포트 하나(PicoLink)를 같이 쓴다.

  cap = open_pico()                 # /dev/serial/by-id/*PicoDS* 자동
  top, bottom = cap.read()          # 256x192 BGR 두 장 (Pico 는 128x96 → 2배 확대)
  ctl = PicoController("ds")        # ctl.press("A") / ctl.press_many(["A","B"])

프로토콜은 pico_ds/main.c 머리말 참고.
"""
import glob
import os
import struct
import termios
import threading
import time
from collections import deque

import numpy as np

import capture_3ds
import platforms

DS_W, DS_H = 256, 192
# 버튼 비트 순서 = main.c 의 BTN_PINS
BUTTON_BITS = ("A", "B", "X", "Y", "L", "R", "START", "SELECT",
               "UP", "DOWN", "LEFT", "RIGHT", "POWER")
ALIASES = {"PLUS": "START", "MINUS": "SELECT", "DPAD_UP": "UP", "DPAD_DOWN": "DOWN",
           "DPAD_LEFT": "LEFT", "DPAD_RIGHT": "RIGHT"}
# 매크로 쪽 이름(handheld_pad.BUTTONS 는 DPAD_*)
_PAD_NAME = {"UP": "DPAD_UP", "DOWN": "DPAD_DOWN", "LEFT": "DPAD_LEFT", "RIGHT": "DPAD_RIGHT"}
FRAME_MAGIC = b"DSF1"
RAW_MAGIC = b"DSR1"
HDR = 12
MAX_PRESS_MS = 5000


class PicoError(capture_3ds.CaptureError):
    pass


def find_ports():
    """꽂혀 있는 PicoDS 시리얼 장치 경로들"""
    return sorted(glob.glob("/dev/serial/by-id/*PicoDS*"))


def resolve_port(port=None):
    if port and port != "auto":
        return port
    env = os.environ.get("PICO_DS_PORT")
    if env:
        return env
    ports = find_ports()
    if not ports:
        raise PicoError("PicoDS 장치를 찾지 못했어요 (USB 연결·펌웨어 확인, /dev/serial/by-id/ 에 PicoDS 가 있어야 함)")
    return ports[0]


def rgb332_to_bgr(a, w, h):
    """RGB332 바이트 배열 → h x w BGR (각 색을 0~255 로 늘림)"""
    v = np.frombuffer(a, np.uint8).reshape(h, w)
    r = ((v >> 5) & 7).astype(np.uint16) * 255 // 7
    g = ((v >> 2) & 7).astype(np.uint16) * 255 // 7
    b = (v & 3).astype(np.uint16) * 255 // 3
    return np.dstack([b, g, r]).astype(np.uint8)


def upscale(img, w=DS_W, h=DS_H):
    fy, fx = h // img.shape[0], w // img.shape[1]
    if fy == 1 and fx == 1:
        return img
    return np.repeat(np.repeat(img, fy, axis=0), fx, axis=1)


class Parser:
    """시리얼로 들어오는 바이트를 화면 / 원시 캡처 / 텍스트로 나눈다.
    feed(bytes) → [("frame", seq, top, bottom) | ("raw", rate, samples) | ("text", str)]"""

    def __init__(self):
        self.buf = bytearray()
        self.dropped = 0

    def feed(self, data):
        self.buf += data
        out = []
        while True:
            ev = self._one()
            if ev is None:
                break
            out.append(ev)
        return out

    def _one(self):
        b = self.buf
        while b:
            if b[0] == ord("#"):
                nl = b.find(b"\n")
                if nl < 0:
                    return None if len(b) < 512 else self._skip(1)
                again = b.find(b"#", 1, nl)
                if again > 0:                    # 깨진 조각 뒤에 진짜 텍스트
                    del b[:again]
                    continue
                text = bytes(b[1:nl]).decode("utf-8", "replace").strip()
                del b[:nl + 1]
                return ("text", text)
            if b[:4] == FRAME_MAGIC[:len(b[:4])] or b[:4] == RAW_MAGIC[:len(b[:4])]:
                if len(b) < HDR:
                    return None
                if b[:4] == FRAME_MAGIC:
                    seq, w, h, fmt, _flags = struct.unpack_from("<HBBBB", b, 4)
                    if fmt != 1 or not w or not h:
                        self._skip(1)
                        continue
                    n = HDR + 2 * w * h
                    if len(b) < n:
                        return None
                    top = rgb332_to_bgr(bytes(b[HDR:HDR + w * h]), w, h)
                    bot = rgb332_to_bgr(bytes(b[HDR + w * h:n]), w, h)
                    del b[:n]
                    return ("frame", seq, top, bot)
                if b[:4] == RAW_MAGIC:
                    count, rate = struct.unpack_from("<II", b, 4)
                    if count > 1 << 20:
                        self._skip(1)
                        continue
                    n = HDR + 2 * count
                    if len(b) < n:
                        return None
                    samples = np.frombuffer(bytes(b[HDR:n]), "<u2").copy()
                    del b[:n]
                    return ("raw", rate, samples)
            # 알 수 없는 바이트: 다음 시작 표시까지 버림
            self._skip(1)
        return None

    def _skip(self, n):
        b = self.buf
        cut = len(b)
        for m in (b"#", FRAME_MAGIC, RAW_MAGIC):
            i = b.find(m, n)
            if 0 <= i < cut:
                cut = i
        self.dropped += cut
        del b[:cut]
        return None


class PicoLink:
    """포트 하나를 화면 리더와 버튼이 같이 쓴다 (경로마다 하나)"""
    _links = {}
    _links_lock = threading.Lock()

    @classmethod
    def get(cls, port=None):
        path = resolve_port(port)
        real = os.path.realpath(path)
        with cls._links_lock:
            link = cls._links.get(real)
            if link is None:
                link = cls._links[real] = cls(path)
            return link

    def __init__(self, path):
        self.path = path
        self.fd = None
        self.wlock = threading.Lock()
        self.parser = Parser()
        self.frames = deque(maxlen=4)
        self.texts = deque(maxlen=50)
        self.raws = deque(maxlen=2)
        self.cond = threading.Condition()
        self.reader = None
        self.error = None
        self.users = 0

    # ------------------------------------------------ 열기/닫기
    def open(self):
        if self.fd is not None:
            return
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_NOCTTY)
        except OSError as e:
            raise PicoError(f"PicoDS({self.path})를 열 수 없어요: {e}")
        attrs = termios.tcgetattr(fd)
        attrs[0] = attrs[1] = attrs[3] = 0
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[4] = attrs[5] = termios.B115200
        attrs[6][termios.VMIN] = 0
        attrs[6][termios.VTIME] = 1          # 0.1초마다 깨어남
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        termios.tcflush(fd, termios.TCIOFLUSH)
        self.fd = fd
        self.error = None
        self.reader = threading.Thread(target=self._read_loop, daemon=True)
        self.reader.start()

    def close(self):
        fd, self.fd = self.fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if self.reader and self.reader is not threading.current_thread():
            self.reader.join(timeout=1)
        self.reader = None

    def _read_loop(self):
        while self.fd is not None:
            try:
                data = os.read(self.fd, 65536)
            except OSError as e:
                if self.fd is not None:
                    self.error = f"PicoDS 읽기 실패 (빠졌나요?): {e}"
                    try:
                        os.close(self.fd)
                    except OSError:
                        pass
                    self.fd = None
                break
            if not data:
                continue
            evs = self.parser.feed(data)
            if not evs:
                continue
            with self.cond:
                for ev in evs:
                    if ev[0] == "frame":
                        self.frames.append(ev[1:])
                    elif ev[0] == "raw":
                        self.raws.append(ev[1:])
                    else:
                        self.texts.append(ev[1])
                self.cond.notify_all()
        with self.cond:
            self.cond.notify_all()

    # ------------------------------------------------ 보내기/받기
    def send(self, line):
        if self.fd is None:
            self.open()
        with self.wlock:
            try:
                os.write(self.fd, (line.rstrip("\n") + "\n").encode())
            except (OSError, TypeError) as e:
                self.close()
                raise PicoError(f"PicoDS 전송 실패 (빠졌나요?): {e}")

    def wait_frame(self, timeout=0.5):
        end = time.monotonic() + timeout
        with self.cond:
            while not self.frames:
                if self.fd is None:
                    raise PicoError(self.error or "PicoDS 연결 끊김")
                left = end - time.monotonic()
                if left <= 0:
                    return None
                self.cond.wait(left)
            return self.frames.popleft()

    def ask(self, line, prefix="", timeout=1.0):
        """텍스트 응답을 기다린다 (prefix 로 시작하는 첫 줄)"""
        with self.cond:
            self.texts.clear()
        self.send(line)
        end = time.monotonic() + timeout
        with self.cond:
            while True:
                for t in list(self.texts):
                    if t.startswith(prefix):
                        self.texts.remove(t)
                        return t
                left = end - time.monotonic()
                if left <= 0 or self.fd is None:
                    return None
                self.cond.wait(left)

    def pop_texts(self, prefix=""):
        """받아 둔 텍스트 중 prefix 로 시작하는 것을 모두 꺼냄 (타이밍 스크립트의 #step 보고 등)"""
        with self.cond:
            got = [t for t in self.texts if t.startswith(prefix)]
            for t in got:
                self.texts.remove(t)
            return got

    def raw_capture(self, timeout=3.0):
        with self.cond:
            self.raws.clear()
            self.texts.clear()
        self.send("R")
        end = time.monotonic() + timeout
        with self.cond:
            while not self.raws:
                for t in self.texts:
                    if t.startswith("raw"):
                        raise PicoError(t)
                left = end - time.monotonic()
                if left <= 0 or self.fd is None:
                    raise PicoError("원시 캡처 응답 없음")
                self.cond.wait(left)
            return self.raws.popleft()


def config_line(cfg):
    keys = ("lead", "delay", "swap", "ispl", "igsp", "vlead", "phase")
    parts = [f"{k}={int(cfg[k])}" for k in keys if k in cfg]
    return "C " + " ".join(parts) if parts else None


def load_config(home=None):
    """~/pico_ds.json 의 화면 설정 (lead, delay, swap, ispl, igsp, vlead, phase, every). 없으면 {}"""
    import json
    home = home or os.path.expanduser("~")
    path = os.path.join(home, "pico_ds.json")
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


class PicoDS:
    """capture_3ds 보드 클래스와 같은 함수: open() / read() / close(), NAME, serial"""
    NAME = "PicoDS"

    def __init__(self, port=None, config=None, every=None):
        self.port = port
        self.serial = None
        self.config = load_config() if config is None else config
        self.every = every or int(self.config.get("every", 2))
        self.link = None

    def open(self):
        self.link = PicoLink.get(self.port)
        self.link.open()
        self.serial = os.path.basename(self.link.path)
        line = config_line(self.config)
        if line:
            self.link.ask(line, "ok config")
        self.link.send(f"S {self.every}")
        return self

    def read(self, timeout_ms=500):
        fr = self.link.wait_frame(timeout_ms / 1000)
        if fr is None:
            if self.link.fd is None:
                raise PicoError(self.link.error or "PicoDS 연결 끊김")
            return None
        _seq, top, bot = fr
        return upscale(top), upscale(bot)

    def info(self):
        return self.link.ask("I", "picods")

    def close(self):
        if self.link is None:
            return
        try:
            self.link.send("X")
        except PicoError:
            pass
        self.link = None


def open_pico(port=None, config=None):
    return PicoDS(port, config).open()


def button_mask(buttons):
    m = 0
    for b in buttons:
        b = ALIASES.get(str(b).upper(), str(b).upper())
        if b not in BUTTON_BITS:
            raise ValueError(b)
        m |= 1 << BUTTON_BITS.index(b)
    return m


class PicoController:
    """bdsp_pad 컨트롤러와 같은 함수: state() / press() / press_many() / reconnect()
    POWER 버튼도 있음 (press("POWER", 0.5) = 전원 스위치 0.5초)"""

    def __init__(self, platform, port=None):
        import handheld_pad
        self.platform = platform
        self.port = port
        self.allowed = set(handheld_pad.BUTTONS[platform]) | {"POWER"}
        self.lock = threading.Lock()

    def _link(self):
        link = PicoLink.get(self.port)
        if link.fd is None:
            link.open()
        return link

    def _check(self, button):
        import bdsp_pad
        b = ALIASES.get(str(button).upper(), str(button).upper())
        if _PAD_NAME.get(b, b) not in self.allowed or b not in BUTTON_BITS:
            raise bdsp_pad.PadError(f"PicoDS로 {platforms.label(self.platform)}에 보낼 수 없는 버튼: {button}")
        return b

    def state(self):
        try:
            path = resolve_port(self.port)
        except PicoError:
            return "unreachable"
        return "connected" if os.path.exists(path) else "unreachable"

    def press_many(self, buttons, down=0.1):
        import bdsp_pad
        bs = [self._check(b) for b in buttons]
        ms = max(1, min(MAX_PRESS_MS, int(round(down * 1000))))
        with self.lock:
            try:
                self._link().send(f"P {button_mask(bs):x} {ms}")
            except PicoError as e:
                raise bdsp_pad.PadError(str(e))
            time.sleep(ms / 1000)          # 다른 컨트롤러처럼 다 누를 때까지 기다림

    def press(self, button, down=0.1):
        self.press_many([button], down)

    def reconnect(self, timeout=60.0):
        try:
            link = PicoLink.get(self.port)
            link.close()
            link.open()
            return True
        except PicoError:
            return False


# ------------------------------------------------------------ 진단 (원시 캡처 분석)
SIG_SPL, SIG_GSP, SIG_DCLK = 9, 10, 11


def _edges(bits):
    d = np.diff(bits.astype(np.int8))
    return np.flatnonzero(d == 1) + 1, np.flatnonzero(d == -1) + 1


def analyze_raw(samples, rate):
    """원시 캡처(비트 0~11 = GPIO0~11)를 보고 신호 상태와 추천 설정을 dict 로.
    rising/falling 은 샘플 번호. 동기 신호가 '짧게 튀는 쪽'을 활성 상태로 본다."""
    s = np.asarray(samples, np.uint16)
    out = {"rate": rate, "n": int(len(s)), "us": len(s) / rate * 1e6}
    bit = {k: ((s >> k) & 1).astype(np.uint8) for k in range(12)}

    def toggles(k):
        return int(np.count_nonzero(np.diff(bit[k])))

    out["data_toggles"] = [toggles(k) for k in range(9)]
    out["dead_data"] = [k for k in range(9) if out["data_toggles"][k] == 0]

    # DCLK 주파수
    r, _f = _edges(bit[SIG_DCLK])
    out["dclk_hz"] = float(rate / np.median(np.diff(r))) if len(r) > 2 else 0.0

    for name, k in (("spl", SIG_SPL), ("gsp", SIG_GSP)):
        hi = float(bit[k].mean())
        active_low = hi > 0.5
        b = 1 - bit[k] if active_low else bit[k]
        rise, fall = _edges(b)
        info = {"high_ratio": hi, "active_low": active_low, "pulses": int(len(rise))}
        if len(rise) > 1:
            info["period_us"] = float(np.median(np.diff(rise)) / rate * 1e6)
        if len(rise) and len(fall):
            w = [int(f - r0) for r0 in rise for f in fall[fall > r0][:1]]
            if w:
                info["width_us"] = float(np.median(w) / rate * 1e6)
        out[name] = info

    # 줄 하나당 DCLK 수 (lead 는 sweep 으로 화면을 보고 고른다)
    spl = out["spl"]
    b = 1 - bit[SIG_SPL] if spl["active_low"] else bit[SIG_SPL]
    rise, _ = _edges(b)
    dr, _ = _edges(bit[SIG_DCLK])
    if len(rise) > 1 and len(dr):
        counts = [int(np.count_nonzero((dr > a) & (dr <= c))) for a, c in zip(rise[:-1], rise[1:])]
        out["dclk_per_line"] = int(np.median(counts))
    out["ispl"] = 1 if spl["active_low"] else 0
    out["igsp"] = 1 if out["gsp"]["active_low"] else 0
    return out


def format_analysis(a):
    lines = [f"원시 캡처 {a['n']}샘플 ({a['us']:.0f}µs, {a['rate'] / 1e6:.2f}MHz)"]
    lines.append(f"DCLK 약 {a['dclk_hz'] / 1e6:.2f}MHz" if a["dclk_hz"] else
                 "DCLK 가 안 바뀜 → GPIO11 배선 확인")
    for name in ("spl", "gsp"):
        i = a[name]
        txt = f"{name.upper()}: {'LOW 활성' if i['active_low'] else 'HIGH 활성'}, 펄스 {i['pulses']}개"
        if "period_us" in i:
            txt += f", 주기 {i['period_us']:.1f}µs"
        if "width_us" in i:
            txt += f", 폭 {i['width_us']:.2f}µs"
        lines.append(txt)
    if "dclk_per_line" in a:
        lines.append(f"줄당 DCLK {a['dclk_per_line']}개 (256 + 앞뒤 여분이면 정상)")
    if a["dead_data"]:
        lines.append("안 바뀌는 데이터선: GPIO " + ", ".join(map(str, a["dead_data"]))
                     + " (화면이 단색이 아니면 배선 확인)")
    lines.append(f"추천 설정: ispl={a['ispl']} igsp={a['igsp']}")
    return "\n".join(lines)
