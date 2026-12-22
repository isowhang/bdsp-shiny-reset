"""Loopy 휴대용 게임기 캡처보드 리더 (리눅스, libusb/pyusb)

사용자가 쓰던 윈도우용 3ds_capture.exe(Loopy 공식)를 대신한다. 지원 보드:
  N3DSXL : New 3DS XL 용 (FTDI FT601, USB3)            0403:601e 등, 제품명 "N3DSXL"
  Old3DS : 구형 3DS 용 (USB2)                          16d0:06a3
  OldDS  : DS 용 (USB2, 예전 Loopy DS 보드)            16d0:0647
프로토콜은 cc3dsfs(MIT, Lorenzooone, github.com/Lorenzooone/cc3dsfs)의
3dscapture_ftd3_*.cpp, usb_ds_3ds_capture.cpp(Loopy 예제 코드 기반)를 파이썬으로 옮긴 것.
2024년 이후 나온 새 Loopy DS 보드(FTDI FT2232H 계열)는 아직 지원하지 않는다.

  cap = open_capture()        # 꽂혀 있는 보드를 찾아 연다
  top, bottom = cap.read()    # BGR ndarray. 3DS: 240x400 / 240x320, DS: 192x256 둘. 실패하면 None
  cap.close()

필요: apt install python3-usb (pyusb) + udev 규칙(setup_3ds_capture.sh).
3D 캡처는 쓰지 않는다 (항상 2D 펌웨어로 바꿔서 연다).
"""
import array
import struct
import time

import numpy as np

FTDI_VID = 0x0403
FTD3_PIDS = (0x601E, 0x601F, 0x602A, 0x602B, 0x602C, 0x602D, 0x602F)
PRODUCT_NAMES = ("N3DSXL", "N3DSXL.2")

# FT601 명령 채널
CMD_EP = 0x01            # 명령을 보내는 bulk 엔드포인트
CMD_INTERFACE = 0
BULK_INTERFACE = 1
CREATE_PIPE_ID = 0x82
CMD_ABORT = 0
CMD_RW_PREPARE = 1
CMD_SET_STREAM = 2
CMD_CREATE = 3
CMD_DESTROY = 3
CMD_TIMEOUT_MS = 500

# 보드의 데이터 파이프
BULK_OUT = 0x02
BULK_IN = 0x82
CFG_WAIT = 0.2

# 화면 크기와 한 프레임 크기
TOP_W, BOT_W, H = 400, 320, 240
COLS = TOP_W + BOT_W                 # 프레임은 화면의 '세로줄' 720개 (줄마다 240픽셀)
TOP_ONLY_COLS = TOP_W - BOT_W        # 처음 80줄은 위 화면만
VIDEO_SIZE = COLS * H * 3            # 518400 (RGB888)
AUDIO_SIZE = 1096 * 16 * 2
EXTRA = 1 << 10
CAPTURE_SIZE = (VIDEO_SIZE + AUDIO_SIZE + EXTRA + EXTRA) & ~(EXTRA - 1)   # 한 번에 요청하는 크기
MAX_VALID = CAPTURE_SIZE - EXTRA     # 이보다 크게 오면 깨진 프레임

# 처음 80줄 → 위 화면 0~79, 그 뒤 640줄은 아래/위 화면이 한 줄씩 번갈아
_TOP_IDX = np.concatenate([np.arange(TOP_ONLY_COLS),
                           TOP_ONLY_COLS + 1 + 2 * np.arange(BOT_W)])
_BOT_IDX = TOP_ONLY_COLS + 2 * np.arange(BOT_W)


class CaptureError(Exception):
    pass


def decode_frame(buf, flip=False):
    """원시 프레임 → (위 화면, 아래 화면) BGR 이미지.

    캡처보드는 3DS 화면을 세로줄(240픽셀, 아래→위 순서) 단위로 보낸다.
    방향이 뒤집혀 보이면 flip=True (실기에서 tools/capture_3ds_test.py 로 확인).
    """
    if len(buf) < VIDEO_SIZE:
        raise ValueError("프레임이 너무 짧음")
    cols = np.frombuffer(buf, np.uint8, VIDEO_SIZE).reshape(COLS, H, 3)
    top = np.rot90(cols[_TOP_IDX])       # (240, 400, 3)
    bot = np.rot90(cols[_BOT_IDX])       # (240, 320, 3)
    if flip:
        top, bot = top[::-1, ::-1], bot[::-1, ::-1]
    # RGB → BGR (OpenCV 순서), 메모리 연속으로
    return (np.ascontiguousarray(top[:, :, ::-1]),
            np.ascontiguousarray(bot[:, :, ::-1]))


def find_devices():
    """연결된 N3DSXL 보드 목록 [(usb.core.Device, 시리얼)]"""
    import usb.core
    import usb.util
    found = []
    for pid in FTD3_PIDS:
        for dev in usb.core.find(find_all=True, idVendor=FTDI_VID, idProduct=pid):
            try:
                name = usb.util.get_string(dev, dev.iProduct)
                serial = usb.util.get_string(dev, dev.iSerialNumber) or ""
            except (usb.core.USBError, ValueError) as e:
                raise CaptureError(
                    f"캡처보드 정보를 읽을 권한이 없어요 ({e}). setup_3ds_capture.sh 로 "
                    "udev 규칙을 설치하고 보드를 다시 꽂아 주세요.")
            if name in PRODUCT_NAMES:
                found.append((dev, serial))
    return found


class N3DSXL:
    NAME = "N3DSXL"

    def __init__(self, serial=None, flip=False):
        self.want_serial = serial
        self.flip = flip
        self.dev = None
        self.serial = None
        self.has_3d = None
        self._cmd_id = 0
        self._buf = None

    # ---------------------------------------------------- FT601 저수준
    def _cmd(self, pipe, command, length=None, timeout=CMD_TIMEOUT_MS):
        """FT601 세션 명령 (20바이트). length 가 있으면 길이 명령, 없으면 포인터 명령"""
        self._cmd_id = (self._cmd_id + 1) & 0xFFFFFFFF
        pre = struct.pack("<IBBH", self._cmd_id, pipe, command, 0)
        if length is None:
            body = struct.pack("<QI", 0, 0)
        else:
            body = struct.pack("<IQ", length, 0)
        data = pre + body
        n = self.dev.write(CMD_EP, data, timeout)
        if n != len(data):
            raise CaptureError("명령 전송 실패")

    def _write_pipe(self, pipe, data, timeout=CMD_TIMEOUT_MS):
        self._cmd(pipe, CMD_RW_PREPARE, len(data), timeout)
        return self.dev.write(pipe, bytes(data), timeout)

    def _read_pipe(self, pipe, length, timeout=CMD_TIMEOUT_MS):
        self._cmd(pipe, CMD_RW_PREPARE, length, timeout)
        return self.dev.read(pipe, length, timeout)

    def _abort_pipe(self, pipe):
        self._cmd(pipe, CMD_ABORT)
        self._cmd(pipe, CMD_ABORT)
        self._cmd(pipe, CMD_DESTROY)

    def _setup_connection(self, dev):
        import usb.core
        import usb.util
        self.dev = dev
        for intf in (CMD_INTERFACE, BULK_INTERFACE):
            try:
                if dev.is_kernel_driver_active(intf):
                    dev.detach_kernel_driver(intf)
            except (usb.core.USBError, NotImplementedError):
                pass
        try:
            cfg = dev.get_active_configuration()
            if cfg.bConfigurationValue != 1:
                dev.set_configuration(1)
        except usb.core.USBError:
            dev.set_configuration(1)
        usb.util.claim_interface(dev, CMD_INTERFACE)
        for idx in (0x8000, 0x8400):
            r = dev.ctrl_transfer(0xC0, 3, 1, idx, 4, CMD_TIMEOUT_MS)
            if len(r) != 4:
                raise CaptureError("초기 응답 이상")
        usb.util.claim_interface(dev, BULK_INTERFACE)
        self._cmd(CREATE_PIPE_ID, CMD_ABORT)
        self._cmd(CREATE_PIPE_ID, CMD_CREATE)

    def _release(self):
        import usb.util
        if self.dev is None:
            return
        try:
            usb.util.release_interface(self.dev, CMD_INTERFACE)
            usb.util.release_interface(self.dev, BULK_INTERFACE)
        except Exception:
            pass
        try:
            usb.util.dispose_resources(self.dev)
        except Exception:
            pass

    # ---------------------------------------------------- 보드 설정 (SPI)
    def _spi(self, enable):
        self._write_pipe(BULK_OUT, [0x40, 0x80 if enable else 0x00, 0, 0])

    def _drain(self):
        """예전 스트림이 남아 있으면 비운다 (보드가 응답을 안 할 때 대비)"""
        import usb.core
        t0 = time.monotonic()
        try:
            self._spi(True)
            self._read_pipe(BULK_IN, 0x100000, int(CFG_WAIT * 1000))
        except usb.core.USBError:
            pass
        left = CFG_WAIT - (time.monotonic() - t0)
        if left > 0:
            time.sleep(left + 0.001)

    def _spi_probe(self):
        self._spi(True)
        self._write_pipe(BULK_OUT, [0x80, 0x01, 0xAB, 0x00])
        self._write_pipe(BULK_OUT, [0x90, 0x08, 0x03, 0x02, 0, 0, 0, 0])
        self._read_pipe(BULK_IN, 0x10)
        self._write_pipe(BULK_OUT, [0x80, 0x01, 0xAB, 0x00])
        self._spi(False)

    def _load_firmware(self, fw_id, switching):
        self._spi(True)
        self._write_pipe(BULK_OUT, [0x42 + min(fw_id, 1), 0, 0, 0])
        time.sleep(CFG_WAIT)
        if switching:
            self._spi(True)
        self._spi(False)

    def _read_config_3d(self):
        self._spi(True)
        self._write_pipe(BULK_OUT, [0x98, 0x05, 0x9F, 0x00])
        r = self._read_pipe(BULK_IN, 0x10)
        self.has_3d = not (len(r) > 3 and r[3] != 0xC1)
        self._spi(False)

    # ---------------------------------------------------- 공개 함수
    def open(self):
        devs = find_devices()
        if self.want_serial:
            devs = [d for d in devs if d[1] == self.want_serial]
        if not devs:
            raise CaptureError("N3DSXL 캡처보드를 찾지 못했어요 (USB3 포트, 3DS 전원 확인)")
        dev, self.serial = devs[0]

        # cc3dsfs 와 같은 순서: 연결 → 비우기 → 닫기 → 다시 연결 → 설정
        self._setup_connection(dev)
        self._drain()
        try:
            self._abort_pipe(BULK_IN)
        except Exception:
            pass
        self._release()
        self._setup_connection(dev)
        self._spi_probe()
        self._load_firmware(1, False)
        self._read_config_3d()
        if self.has_3d:
            # 3D 지원 보드는 펌웨어 1 = 3D. 분석엔 2D면 충분하므로 0 으로 바꾼다
            self._load_firmware(0, True)
        self._cmd(BULK_IN, CMD_SET_STREAM, CAPTURE_SIZE)
        self._abort_pipe(BULK_IN)
        self._cmd(BULK_IN, CMD_SET_STREAM, CAPTURE_SIZE)
        self._buf = array.array("B", bytes(CAPTURE_SIZE))   # pyusb 는 array.array 버퍼만 받음
        return self

    def read_raw(self, timeout_ms=500):
        """원시 프레임 한 장 (memoryview). 깨진 프레임이면 None"""
        import usb.core
        try:
            n = self.dev.read(BULK_IN, self._buf, timeout_ms)
        except usb.core.USBTimeoutError:
            return None
        except usb.core.USBError as e:
            raise CaptureError(f"캡처보드 읽기 실패 (연결 끊김?): {e}")
        if n < VIDEO_SIZE or n > MAX_VALID:
            return None
        return memoryview(self._buf)[:n]

    def read(self, timeout_ms=500):
        raw = self.read_raw(timeout_ms)
        if raw is None:
            return None
        return decode_frame(raw, self.flip)

    def close(self):
        if self.dev is None:
            return
        try:
            self._abort_pipe(BULK_IN)
        except Exception:
            pass
        self._release()
        self.dev = None


def compose(top, bottom):
    """위/아래 화면을 위아래로 붙인 한 장 (항상 400x480 = 5:6, 웹·앱 미리보기 비율 고정).
    DS 화면(256x192)은 320x240 으로 키워서 가운데에 놓는다"""
    import cv2
    out = np.zeros((H * 2, TOP_W, 3), np.uint8)
    for y0, im in ((0, top), (H, bottom)):
        if im.shape[0] != H:
            im = cv2.resize(im, (BOT_W, H), interpolation=cv2.INTER_NEAREST)
        x = (TOP_W - im.shape[1]) // 2
        out[y0:y0 + H, x:x + im.shape[1]] = im
    return out


# =====================================================================
# 구형 3DS / DS 용 Loopy 보드 (USB2, 16d0:06a3 / 16d0:0647)
# =====================================================================
LOOPY_VID = 0x16D0
OLD3DS_PID = 0x06A3
OLDDS_PID = 0x0647
USB_PKT = 512

DS_W, DS_H = 256, 192
DS_VIDEO_SIZE = DS_W * DS_H * 2 * 2          # 두 화면, 픽셀당 2바이트
DS_FRAMEINFO_SIZE = (DS_H >> 3) * 2 + 4 + 1 + 11
O3DS_CAPTURE_SIZE = VIDEO_SIZE + AUDIO_SIZE  # 영상 + 소리 (sizeof - 여분 512)


def decode_old3ds(buf, flip=False):
    """구형 3DS 보드: 세로줄 720개 중 앞 400줄이 위 화면, 뒤 320줄이 아래 화면 (번갈아 오지 않음)"""
    cols = np.frombuffer(buf, np.uint8, VIDEO_SIZE).reshape(COLS, H, 3)
    top = np.rot90(cols[:TOP_W])
    bot = np.rot90(cols[TOP_W:])
    if flip:
        top, bot = top[::-1, ::-1], bot[::-1, ::-1]
    return (np.ascontiguousarray(top[:, :, ::-1]),
            np.ascontiguousarray(bot[:, :, ::-1]))


def _rgb565_to_bgr(v):
    """DS 보드 픽셀(하위 5비트 R, 6비트 G, 상위 5비트 B) → BGR888"""
    r = (v & 0x1F).astype(np.uint8)
    g = ((v >> 5) & 0x3F).astype(np.uint8)
    b = (v >> 11).astype(np.uint8)
    return np.dstack([(b << 3) | (b >> 2), (g << 2) | (g >> 4), (r << 3) | (r >> 2)])


def decode_oldds(buf, halfline_flags=None):
    """DS 보드: 한 줄씩, 픽셀마다 (아래, 위) 두 화면이 번갈아 온다.

    halfline_flags: 프레임 일부만 왔을 때 보드가 주는 '반 줄(128픽셀)' 유무 비트(48바이트).
    빠진 반 줄은 두 칸 위(=한 줄 위)의 같은 반 줄로 채운다 (cc3dsfs 와 같음).
    """
    half = DS_W // 2
    if halfline_flags is None:
        px = np.frombuffer(buf, "<u2", DS_W * DS_H * 2).reshape(DS_H, DS_W, 2)
        bot, top = px[:, :, 0], px[:, :, 1]
    else:
        src = np.frombuffer(buf, "<u2", len(buf) // 2 // 2 * 2).reshape(-1, 2)
        top = np.zeros((DS_H * 2, half), np.uint16)
        bot = np.zeros((DS_H * 2, half), np.uint16)
        k = 0
        for i in range(DS_H * 2):
            if halfline_flags[i >> 3] & (1 << (i & 7)) and (k + 1) * half <= len(src):
                chunk = src[k * half:(k + 1) * half]
                bot[i], top[i] = chunk[:, 0], chunk[:, 1]
                k += 1
            elif i >= 2:
                bot[i], top[i] = bot[i - 2], top[i - 2]
        top = top.reshape(DS_H, DS_W)
        bot = bot.reshape(DS_H, DS_W)
    return _rgb565_to_bgr(top), _rgb565_to_bgr(bot)


class _LoopyUsb2:
    """구형 3DS / DS 보드 공통 (FX2 계열, vendor 요청 + bulk 2번)"""
    PID = None
    NAME = ""
    CTRL_TIMEOUT = 500
    BULK_TIMEOUT = 500
    CMD_START = 0

    def __init__(self, serial=None, flip=False):
        self.want_serial = serial
        self.flip = flip
        self.dev = None
        self.serial = None
        self.has_3d = False
        self._buf = None

    @classmethod
    def find(cls):
        import usb.core
        import usb.util
        out = []
        for dev in usb.core.find(find_all=True, idVendor=LOOPY_VID, idProduct=cls.PID):
            try:
                serial = usb.util.get_string(dev, dev.iSerialNumber) or ""
            except (usb.core.USBError, ValueError):
                serial = ""
            out.append((dev, serial))
        return out

    def _vend_out(self, req, value=0, data=None):
        return self.dev.ctrl_transfer(0x40, req, value, 0, data, self.CTRL_TIMEOUT)

    def _vend_in(self, req, value, length):
        return self.dev.ctrl_transfer(0xC0, req, value, 0, length, self.CTRL_TIMEOUT)

    def open(self):
        import usb.core
        import usb.util
        devs = self.find()
        if self.want_serial:
            devs = [d for d in devs if d[1] == self.want_serial]
        if not devs:
            raise CaptureError(f"{self.NAME} 캡처보드를 찾지 못했어요")
        self.dev, self.serial = devs[0]
        try:
            if self.dev.is_kernel_driver_active(0):
                self.dev.detach_kernel_driver(0)
        except (usb.core.USBError, NotImplementedError):
            pass
        try:
            if self.dev.get_active_configuration().bConfigurationValue != 1:
                self.dev.set_configuration(1)
        except usb.core.USBError:
            self.dev.set_configuration(1)
        try:
            usb.util.claim_interface(self.dev, 0)
        except usb.core.USBError as e:
            raise CaptureError(f"{self.NAME} 캡처보드 권한 오류 ({e}). setup_3ds_capture.sh 를 실행했나요?")
        self._after_open()
        return self

    def _after_open(self):
        pass

    def _read_frame(self, size):
        """캡처 시작 요청 → 프레임 끝(0바이트 패킷)까지 읽기. (읽은 바이트, 시간초과 여부)"""
        import usb.core
        try:
            self._vend_out(self.CMD_START)
        except usb.core.USBTimeoutError:
            return 0, True
        except usb.core.USBError as e:
            raise CaptureError(f"{self.NAME} 캡처 시작 실패 (연결 끊김?): {e}")
        got = 0
        while got < size:
            want = ((size - got) + USB_PKT - 1) & ~(USB_PKT - 1)
            try:
                data = self.dev.read(0x82, want, self.BULK_TIMEOUT)
            except usb.core.USBTimeoutError:
                return got, True
            except usb.core.USBError as e:
                if getattr(e, "errno", None) == 32:      # pipe 오류 → halt 풀고 이번 프레임 버림
                    try:
                        self.dev.clear_halt(0x82)
                    except usb.core.USBError:
                        pass
                    return 0, True
                raise CaptureError(f"{self.NAME} 캡처보드 읽기 실패 (연결 끊김?): {e}")
            n = len(data)
            if n <= 0:
                break
            n = min(n, len(self._buf) - got)
            self._buf[got:got + n] = data[:n]
            got += n
        return got, False

    def close(self):
        import usb.util
        if self.dev is None:
            return
        try:
            usb.util.release_interface(self.dev, 0)
            usb.util.dispose_resources(self.dev)
        except Exception:
            pass
        self.dev = None


class Old3DS(_LoopyUsb2):
    PID = OLD3DS_PID
    NAME = "구형 3DS"
    CTRL_TIMEOUT = 30
    BULK_TIMEOUT = 50
    CMD_START = 0x40

    def _after_open(self):
        import usb.core
        # 보드 버전 (6 이상이면 3D 지원) - 정보용
        try:
            self._vend_out(0x21, 0x14, bytes([1]))
            v = self._vend_in(0x21, 0x14, 1)
            self.has_3d = len(v) == 1 and v[0] >= 6
        except usb.core.USBError:
            pass
        # 펌웨어 버그 대응: 첫 읽기가 가끔 시간초과 → 한 번 시작 요청 후 잠깐 대기 (cc3dsfs 와 같음)
        try:
            self._vend_out(self.CMD_START)
        except usb.core.USBError:
            pass
        time.sleep(self.BULK_TIMEOUT / 1000)
        self._buf = array.array("B", bytes(O3DS_CAPTURE_SIZE + USB_PKT))

    def read(self, timeout_ms=None):
        n, _ = self._read_frame(O3DS_CAPTURE_SIZE)
        if n < VIDEO_SIZE:
            return None
        return decode_old3ds(memoryview(self._buf)[:n], self.flip)


class OldDS(_LoopyUsb2):
    PID = OLDDS_PID
    NAME = "DS"
    CMD_START = 0x30

    def _after_open(self):
        self._buf = array.array("B", bytes(DS_VIDEO_SIZE + USB_PKT))

    def read(self, timeout_ms=None):
        import usb.core
        n, timed_out = self._read_frame(DS_VIDEO_SIZE)
        if timed_out:
            return None
        flags = None
        if n < DS_VIDEO_SIZE:
            # 일부만 왔음: 어느 반 줄이 왔는지 보드에 물어본다
            try:
                info = bytes(self._vend_in(0x30, 0, DS_FRAMEINFO_SIZE))
            except usb.core.USBError as e:
                raise CaptureError(f"DS 캡처보드 frameinfo 읽기 실패: {e}")
            if len(info) < DS_FRAMEINFO_SIZE - 11 or not info[(DS_H >> 3) * 2 + 4]:
                # LCD 꺼짐 (전원·절전) → 검은 화면
                black = np.zeros((DS_H, DS_W, 3), np.uint8)
                return black, black.copy()
            flags = info[:(DS_H >> 3) * 2]
        return decode_oldds(memoryview(self._buf)[:n], flags)


BOARDS = (("N3DSXL", N3DSXL), ("구형 3DS", Old3DS), ("DS", OldDS))


def list_boards():
    """꽂혀 있는 Loopy 보드 [(종류 이름, 클래스, 시리얼)]"""
    out = [("N3DSXL", N3DSXL, s) for _, s in find_devices()]
    out += [("구형 3DS", Old3DS, s) for _, s in Old3DS.find()]
    out += [("DS", OldDS, s) for _, s in OldDS.find()]
    return out


def open_capture(kind=None, flip=False):
    """꽂혀 있는 캡처보드를 연다. kind: "n3dsxl" / "old3ds" / "oldds" / "pico" (없으면 처음 찾은 것)
    "pico" 는 직접 만든 초판 DS 캡처(capture_pico.py, Raspberry Pi Pico)"""
    if kind == "pico":
        import capture_pico
        return capture_pico.open_pico()
    names = {"n3dsxl": N3DSXL, "old3ds": Old3DS, "oldds": OldDS}
    try:
        boards = list_boards()
    except ImportError:          # pyusb 없음 → PicoDS 만 가능
        boards = []
    if kind:
        boards = [b for b in boards if b[1] is names[kind]]
    if not boards and not kind:
        import capture_pico
        if capture_pico.find_ports():
            return capture_pico.open_pico()
    if not boards:
        raise CaptureError("Loopy 캡처보드를 찾지 못했어요 (USB 연결·게임기 전원 확인)")
    _, cls, serial = boards[0]
    return cls(serial=serial or None, flip=flip).open()
