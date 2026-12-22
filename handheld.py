"""휴대용 게임기(3DS·DS·GBA) 매크로 공통 부품 (Loopy 캡처보드 + 버튼 장치)

새 3DS/DS/GBA 매크로는 이 모듈로 화면과 버튼을 연다:

  import handheld
  grab = handheld.Grabber("ds").start()     # Loopy 캡처보드(자동 인식)를 계속 읽음
  ctl = handheld.open_controller("ds")      # 버튼 장치 (handheld_pad)
  seq = grab.current_seq()
  ctl.press("A")
  for seq, t, scr in grab.frames_after(seq):
      top = scr["top"]                       # 그 플랫폼 기준으로 잘린 화면 (DS면 256x192)
  LOOPY_BOARD=old3ds 처럼 환경변수로 보드를 고정할 수 있다

Grabber 는 bdsp_reset.FrameGrabber 와 같은 함수(current_seq / frames_after / stop)를 가지고,
미리보기도 같은 파일(/dev/shm/bdsp_preview.*)에 써서 웹 모니터·앱이 그대로 보여 준다.
스위치 매크로(bdsp_reset.py)는 이 모듈을 쓰지 않는다.
"""
import os
import threading
import time
from collections import deque

import cv2

import capture_3ds
import platforms
from handheld_pad import open_controller  # noqa: F401  (handheld.open_controller 로 쓰게)

PREVIEW_JPG = "/dev/shm/bdsp_preview.jpg"
PREVIEW_PNG = "/dev/shm/bdsp_preview.png"
PREVIEW_EVERY = 1 / 15


def _atomic_write(path, img, params):
    tmp = path + ".tmp" + os.path.splitext(path)[1]
    try:
        cv2.imwrite(tmp, img, params)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except (OSError, cv2.error):
        pass


class Grabber(threading.Thread):
    """Loopy 캡처보드(N3DSXL·구형 3DS·DS)에서 계속 읽어 최근 몇 초를 보관.
    board: "n3dsxl" / "old3ds" / "oldds" (없으면 꽂혀 있는 것 자동)"""

    def __init__(self, platform, seconds=5, fps=60, flip=None, preview=True, log=print,
                 board=None):
        super().__init__(daemon=True)
        p = platforms.get(platform)
        if p["capture"] != "loopy":
            raise ValueError(f"{p['label']}는 Loopy 캡처보드를 쓰지 않아요")
        self.platform = platform
        if flip is None:
            flip = os.environ.get("N3DSXL_FLIP") == "1"
        self.flip = flip
        self.board = board or os.environ.get("LOOPY_BOARD") or None
        self.cap = None
        self.buf = deque(maxlen=int(seconds * fps))
        self.lock = threading.Lock()
        self.seq = 0
        self.running = False
        self.preview = preview
        self.last_preview = 0.0
        self.log = log
        self.error = None

    def start(self):
        if self.cap is None:
            self.cap = capture_3ds.open_capture(self.board, self.flip)
        else:
            self.cap.open()
        self.log(f"{self.cap.NAME} 캡처보드 연결 "
                 f"(시리얼 {self.cap.serial or '?'})")
        self.running = True
        super().start()
        return self

    def _write_preview(self, top, bottom):
        now = time.monotonic()
        if now - self.last_preview < PREVIEW_EVERY:
            return
        self.last_preview = now
        both = capture_3ds.compose(top, bottom)
        _atomic_write(PREVIEW_JPG, both, [cv2.IMWRITE_JPEG_QUALITY, 80])
        _atomic_write(PREVIEW_PNG, both, [cv2.IMWRITE_PNG_COMPRESSION, 1])

    def run(self):
        t0, n, reported = time.monotonic(), 0, False
        while self.running:
            try:
                fr = self.cap.read()
            except capture_3ds.CaptureError as e:
                self.error = str(e)
                self.log(f"!! {e}")
                self.running = False
                break
            if fr is None:
                continue
            top, bottom = fr
            n += 1
            if not reported and time.monotonic() - t0 >= 10:
                self.log(f"3DS 캡처 실측: 약 {n / (time.monotonic() - t0):.1f}fps")
                reported = True
            raw = {"top": top, "bottom": bottom}
            kind = platforms.source_kind(top)
            scr = {s: platforms.crop(raw, self.platform, s)
                   for s in platforms.screens(self.platform, kind)}
            with self.lock:
                self.seq += 1
                self.buf.append((self.seq, time.monotonic(), scr))
            if self.preview:
                self._write_preview(top, bottom)

    def current_seq(self):
        with self.lock:
            return self.seq

    def frames_after(self, seq):
        with self.lock:
            return [x for x in self.buf if x[0] > seq]

    def latest(self):
        with self.lock:
            return self.buf[-1] if self.buf else None

    def stop(self):
        self.running = False
        if self.is_alive():
            self.join(timeout=2)
        if self.cap is not None:
            self.cap.close()
