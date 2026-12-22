#!/usr/bin/env python3
"""BDSP 전설 고정 심볼 리셋 루프 (NXBT) + 캡처보드 화면 인식으로 이로치 자동 판별

리셋 대상(디아루가, 레지아이스 ...)별 설정은 bdsp_targets.py 에 있고,
~/bdsp_target 파일로 고른다 (없으면 디아루가).

판별 방법
  1) 시간: 배틀 진입 흰 화면 -> "○○가 나타났다!" 대사 상자까지,
     그리고 그 대사 -> 다음 대사까지 걸린 시간.
     이로치면 반짝이는 연출 때문에 평소보다 늦어진다. (대상과 무관한 공통 연출)
  2) 색: 대사 상자가 뜬 순간 포켓몬 위치의 색 비율 (대상별 설정, 끌 수 있음).
하나라도 평소와 다르면 자동으로 멈춘다. 화면 인식에 실패해도 멈춘다.
"""
import os
import getpass
import csv
import signal
import json
import time
import datetime
import threading
import shutil
import subprocess
import statistics
import urllib.parse
import urllib.request
from collections import deque

import cv2
import numpy as np

import bdsp_targets
import machines
import bdsp_pad

# ===== 타이밍 설정 (초) =====
# 이제 시간을 정해 두고 누르는 대신, 화면을 확인하면서 다음 단계로 넘어가요.
# 버튼이 씹히면 화면이 안 바뀌니까 다시 눌러요.
TITLE_A_GAP     = 0.7   # 타이틀~필드 도착까지 A를 누르는 간격 (도착이 보이면 바로 멈춤)
TITLE_TIMEOUT   = 75.0  # 게임 실행 후 필드(세이브한 시작 위치)에 도착하기까지 최대 시간
LAUNCH_A_GAP    = 1.0   # 게임 실행 직후(사용자 선택 화면) A 간격
UP_HOLD         = 0.25  # 위 방향키를 누르는 시간 (한 칸 이동)
ENCOUNTER_TRIES = 8     # 배틀이 시작될 때까지 A를 누르는 최대 횟수
FAIL_PAUSE_AFTER = 5    # 리셋이 연속으로 이만큼 꼬이면 멈추고 알림

RECONNECT_TIMEOUT = 60.0  # 연결이 끊겼을 때 다시 붙기를 기다리는 최대 시간

DETECT_TIMEOUT  = 30.0  # 인카운터 시작 후 판별 결과를 기다리는 최대 시간
AFTER_NORMAL    = 1.0   # 일반 개체로 판정된 뒤 다음 리셋까지 대기
AUTO_RETRY_MAX  = 3     # 배틀이 아예 시작 안 됐을 때 자동으로 다시 시도할 횟수

# ===== 이 매크로가 맡은 기기 (여러 대일 때. machines.py, ~/bdsp_machines.json) =====
USER = os.environ.get("SUDO_USER") or getpass.getuser()
HOME_DIR   = f"/home/{USER}"
MACHINE_ID = machines.current_id()
MACHINE = machines.get(HOME_DIR, MACHINE_ID)
if MACHINE is None:
    raise SystemExit(f"기기 목록(~/{machines.FILE_NAME})에 '{MACHINE_ID}' 가 없어요")
if MACHINE.get("platform", "switch") != "switch":
    raise SystemExit(f"{MACHINE['label']}: 스위치가 아니에요 (이 매크로는 스위치 전용)")
_MF = machines.files(HOME_DIR, MACHINE_ID)
# 알림 앞에 붙일 기기 이름 (기기가 여러 대일 때만)
MACHINE_TAG = f"[{MACHINE['label']}] " if len(machines.load(HOME_DIR)) > 1 else ""

# ===== 화면 인식 설정 =====
# 캡처보드: 기기 목록의 device (없으면 꽂힌 캡처보드를 이름으로 자동 탐색 → 포트를 옮겨 꽂아도 찾음)
DEVICE_SETTING = MACHINE.get("device")
RECAPTURE_FILE = _MF["recapture"]   # 웹 '캡처보드 다시 찾기' 버튼
CAPTURE_STALL_SEC = 3.0             # 이만큼 새 프레임이 없으면 캡처보드를 다시 찾아 엶
CAP_W, CAP_H = 1280, 720       # 캡처 해상도
# 컨트롤러: 기기 목록의 pad_url (main 은 환경변수 BDSP_PAD_URL). 없으면 이 컴퓨터의 블루투스(Pi 단독)
PAD_URL = MACHINE.get("pad_url") or os.environ.get("BDSP_PAD_URL")
# 캡처 fps: 홈서버(원격 컨트롤러 모드)는 60, Pi 단독은 30 (Pi 3B는 어차피 5~11fps 처리)
CAP_FPS = int(os.environ.get("BDSP_CAP_FPS") or (60 if PAD_URL else 30))
AN_W, AN_H = 640, 360          # 분석 크기 (아래 좌표는 이 크기 기준)
PREVIEW_W, PREVIEW_H = 512, 288   # 카운터 화면에 보여 줄 미리보기 크기
PREVIEW_EVERY = 0.2               # 미리보기 PNG 갱신 간격 (초, 앱/예전 화면용)
PREVIEW_FILE = _MF["preview_png"]   # 메모리(/dev/shm)에 저장 (SD카드 보호)
# 웹 실시간 화면(MJPEG 스트림)용 JPEG. 홈서버는 초당 15장, Pi 단독은 PNG 와 같은 간격
PREVIEW_JPG = _MF["preview_jpg"]
PREVIEW_JPG_EVERY = 1 / 15 if PAD_URL else PREVIEW_EVERY
# 웹 스트림 화질: 홈서버는 원본 캡처에서 960x540 / 품질 85, Pi 단독은 예전 크기
if PAD_URL:
    PREVIEW_JPG_W, PREVIEW_JPG_H, PREVIEW_JPG_Q = 960, 540, 85
else:
    PREVIEW_JPG_W, PREVIEW_JPG_H, PREVIEW_JPG_Q = 512, 288, 80
PREVIEW_JPG_W = int(os.environ.get("BDSP_PREVIEW_W") or PREVIEW_JPG_W)
PREVIEW_JPG_H = PREVIEW_JPG_W * 9 // 16

DELTA_MARGIN = 0.6   # 평소보다 이만큼(초) 늦으면 이로치 의심
NEXT_BOX_TIMEOUT = 8.0   # "나타났다!" 다음 대사가 이 시간 안에 안 나오면 의심
HISTORY      = 20    # 기준값을 계산할 최근 일반 개체 수

# ===== 파일 경로 (sudo로 실행해도 내 홈 폴더 사용) =====
# 제어/상태 파일은 기기마다 하나 (main 은 예전 이름 ~/bdsp_stop, ~/bdsp_quit, ~/bdsp_state)
PAUSE_FILE = _MF["pause"]            # 있으면 일시정지
QUIT_FILE  = _MF["quit"]             # 있으면 종료
STATE_FILE = _MF["state"]            # 현재 상태 (화면 표시용)
NTFY_FILE  = f"{HOME_DIR}/bdsp_ntfy_topic.txt"  # 휴대폰 알림 주제 이름 (없으면 알림 끔)
MIN_FREE_MB = 500                                # 남은 공간이 이보다 적으면 사진 저장 중단

# ===== 리셋 대상 (시작할 때 ~/bdsp_target 에서 한 번 읽음) =====
TARGET = bdsp_targets.current_target(HOME_DIR, _MF["target"])
PROFILE = bdsp_targets.TARGETS[TARGET]
LABEL = PROFILE["label"]
if PROFILE.get("platform", "switch") != "switch":
    # 이 매크로는 스위치(BDSP) 전용. 3DS/DS/GBA 대상은 handheld.py 로 만든 매크로가 맡는다
    raise SystemExit(f"{LABEL}: 스위치 대상이 아니에요 (platform={PROFILE['platform']})")
# 녹화에서 잰 일반 개체 값
#   delta : 하얀 화면 -> "○○가 나타났다!"
#   delta2: "나타났다!" -> 다음 대사 "다녀와! ○○!" (이로치는 반짝임 연출로 늦어짐)
#   blue/teal: 색 비율 (이름은 디아루가 시절 그대로. 대상별 color_main/color_alt 비율)
DEFAULT_BASE = PROFILE["default_base"]
BLUE_DROP = PROFILE["main_drop"]   # main 색 비율이 평소의 이 배수 아래로 떨어지면 의심
TEAL_RISE = PROFILE["alt_rise"]    # alt 색 비율이 평소보다 이만큼 늘면 의심

_P = bdsp_targets.paths(TARGET, _MF["data_home"])   # main 은 예전 경로 그대로, 다른 기기는 ~/bdsp_m_<기기>/
TARGET_DIR = _P["dir"]
COUNT_FILE = _P["count"]    # 누적 리셋 횟수
BASE_FILE  = _P["base"]     # 일반 개체 측정값 기록
LOG_FILE   = _P["log"]      # 매 리셋 측정 결과
SHOT_DIR   = _P["shots"]    # 멈췄을 때 화면 저장
PHOTO_DIR  = _P["photos"]   # 매번 만난 포켓몬 사진 (날짜별 폴더)

B = bdsp_pad.Buttons

# ===== 컨트롤러 =====
# PAD_URL(위) 이 있으면 (홈서버 모드) 그 주소의 Pi pad_server.py 로 버튼 명령을 보낸다.
# 없으면 예전처럼 이 컴퓨터의 블루투스(NXBT)를 직접 쓴다 (Pi 단독 모드).
PAD_TOKEN_FILE = f"{HOME_DIR}/bdsp_pad_token.txt"


# ---------------------------------------------------------------- 파일/신호
class PauseRequested(Exception):
    pass


class QuitRequested(Exception):
    pass


class CycleFailed(Exception):
    """화면이 예상대로 안 바뀜 (버튼 씹힘 등) -> 이번 리셋을 처음부터 다시"""
    pass


class Reconnected(Exception):
    """리셋 도중 연결이 끊겼다가 다시 붙음 -> 이번 리셋을 처음부터 다시"""
    pass


def write_file(path, text):
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, 0o666)


def remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def set_state(state):
    write_file(STATE_FILE, state)


CAPTURE_OK = threading.Event()      # 캡처보드에서 화면이 들어오는 중
CAPTURE_OK.set()


def check_flags():
    if os.path.exists(QUIT_FILE):
        raise QuitRequested
    if os.path.exists(PAUSE_FILE):
        raise PauseRequested
    if not CAPTURE_OK.is_set():
        # 캡처보드가 끊김: 화면 없이 버튼을 누르지 않고 다시 잡힐 때까지 기다린 뒤 이번 리셋을 처음부터
        while not CAPTURE_OK.wait(0.5):
            if os.path.exists(QUIT_FILE):
                raise QuitRequested
        print("  캡처보드 화면이 다시 들어와요. 이번 리셋을 처음부터 다시 할게요.")
        raise Reconnected()


def wait(seconds):
    """기다리는 동안에도 0.1초마다 버튼 신호 확인"""
    end = time.time() + seconds
    while time.time() < end:
        check_flags()
        time.sleep(0.1)


def load_count():
    try:
        with open(COUNT_FILE) as f:
            return int(f.read().strip())
    except (FileNotFoundError, ValueError):
        return 0


def save_count(n):
    write_file(COUNT_FILE, str(n))


# ---------------------------------------------------------------- 휴대폰 알림 (ntfy)
def notify(title, message, priority="default", tags="", image=None):
    """ntfy.sh로 휴대폰 푸시 알림 보내기. 매크로가 멈추지 않게 뒤에서 전송"""
    try:
        with open(NTFY_FILE) as f:
            topic = f.read().strip()
    except FileNotFoundError:
        return
    if not topic:
        return
    title = MACHINE_TAG + title

    def send():
        try:
            params = {"title": title, "priority": priority, "tags": tags}
            if image is not None:
                ok, buf = cv2.imencode(".jpg", image)
                params.update(message=message, filename="screen.jpg")
                data, method = buf.tobytes(), "PUT"
            else:
                data, method = message.encode("utf-8"), "POST"
            url = f"https://ntfy.sh/{topic}?{urllib.parse.urlencode(params)}"
            req = urllib.request.Request(url, data=data, method=method)
            urllib.request.urlopen(req, timeout=20).read()
        except Exception as e:
            print(f"  (휴대폰 알림 전송 실패: {e})")

    threading.Thread(target=send, daemon=True).start()


# ---------------------------------------------------------------- 캡처
class FrameGrabber(threading.Thread):
    """캡처보드에서 계속 프레임을 읽어 최근 몇 초를 보관"""

    def _open(self):
        """캡처보드 찾아서 열기. 성공하면 True"""
        # 웹에서 고른 장치가 있으면 그것, 없으면 기기 목록 설정(없으면 자동 탐색)
        dev = machines.resolve_device(machines.chosen_device(HOME_DIR, MACHINE_ID) or DEVICE_SETTING)
        # 예전 장치를 먼저 닫음 (같은 장치를 다시 열 때 열려 있으면 '사용 중'이라 실패함)
        if getattr(self, "cap", None) is not None:
            self.cap.release()
            self.cap = None
        cap = cv2.VideoCapture(dev, cv2.CAP_V4L2)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAP_W)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAP_H)
        cap.set(cv2.CAP_PROP_FPS, CAP_FPS)
        if not cap.isOpened():
            cap.release()
            return False
        self.cap, self.device = cap, dev
        name = dict(machines.find_captures()).get(dev, "") if isinstance(dev, int) else ""
        print(f"캡처보드: /dev/video{dev} {name}".rstrip() if isinstance(dev, int) else f"캡처보드: {dev}")
        print(f"캡처 설정: {CAP_W}x{CAP_H} @ {cap.get(cv2.CAP_PROP_FPS):.0f}fps 요청")
        return True

    def reopen(self, why):
        """캡처보드를 다시 찾아 엶 (USB 를 뽑았다 꽂거나 포트를 옮겼을 때). 될 때까지 2초마다"""
        print(f"  !! {why} 캡처보드를 다시 찾을게요.")
        CAPTURE_OK.clear()
        try:
            prev = open(STATE_FILE).read().strip()
        except OSError:
            prev = "running"
        set_state("nocapture")
        warned_at = time.monotonic()
        while self.running:
            if self._open():
                self.last_frame = time.monotonic()
                set_state(prev if prev and prev != "nocapture" else "running")
                CAPTURE_OK.set()
                return True
            if warned_at and time.monotonic() - warned_at > 60:
                notify("캡처보드 없음", "1분 넘게 캡처보드를 못 찾고 있어요. USB 연결을 확인해 주세요.",
                       "high", "warning")
                warned_at = None
            time.sleep(2)
        return False

    def __init__(self):
        super().__init__(daemon=True)
        if not self._open():
            raise RuntimeError("캡처보드를 열 수 없어요. 연결을 확인하세요.")
        self.last_frame = time.monotonic()
        self.lock = threading.Lock()
        self.buf = deque(maxlen=max(60, CAP_FPS * 5))   # 약 5초 분량
        # 이로치 의심 때 영상으로 남길 최근 장면 (640x360 JPEG, 약 30fps, CLIP_SEC 초)
        self.clip = deque(maxlen=int(CLIP_SEC * CLIP_FPS))
        self.last_clip = 0.0
        self.seq = 0
        self.running = True
        self.last_preview = 0.0
        self.last_jpg = 0.0

    def _atomic_write(self, path, img, params):
        tmp = path + ".tmp" + os.path.splitext(path)[1]
        try:
            cv2.imwrite(tmp, img, params)
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        except (OSError, cv2.error):
            pass

    def write_preview(self, small, frame):
        now = time.monotonic()
        if now - self.last_jpg < PREVIEW_JPG_EVERY:
            return
        self.last_jpg = now
        big = cv2.resize(frame, (PREVIEW_JPG_W, PREVIEW_JPG_H), interpolation=cv2.INTER_AREA)
        self._atomic_write(PREVIEW_JPG, big, [cv2.IMWRITE_JPEG_QUALITY, PREVIEW_JPG_Q])
        if now - self.last_preview >= PREVIEW_EVERY:
            self.last_preview = now
            view = cv2.resize(small, (PREVIEW_W, PREVIEW_H))
            self._atomic_write(PREVIEW_FILE, view, [cv2.IMWRITE_PNG_COMPRESSION, 1])

    def run(self):
        t0, n0, reported = time.monotonic(), 0, False
        while self.running:
            if os.path.exists(RECAPTURE_FILE):
                try:
                    os.remove(RECAPTURE_FILE)
                except OSError:
                    pass
                self.reopen("'캡처보드 다시 찾기' 요청.")
            ok, frame = self.cap.read() if self.cap is not None else (False, None)
            if not ok:
                if time.monotonic() - self.last_frame > CAPTURE_STALL_SEC:
                    self.reopen(f"{CAPTURE_STALL_SEC:.0f}초 동안 화면이 안 들어와요.")
                time.sleep(0.01)
                continue
            self.last_frame = time.monotonic()
            n0 += 1
            if not reported and time.monotonic() - t0 >= 10:
                print(f"캡처 실측: 약 {n0 / (time.monotonic() - t0):.1f}fps")
                reported = True
            small = cv2.resize(frame, (AN_W, AN_H))
            with self.lock:
                self.seq += 1
                self.buf.append((self.seq, time.monotonic(), small))
            self.write_preview(small, frame)
            now = time.monotonic()
            if now - self.last_clip >= 1.0 / CLIP_FPS - 0.002:
                self.last_clip = now
                ok, jpg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 85])
                if ok:
                    with self.lock:
                        self.clip.append((now, jpg.tobytes()))

    def clip_frames(self):
        with self.lock:
            return list(self.clip)

    def current_seq(self):
        with self.lock:
            return self.seq

    def frames_after(self, seq):
        with self.lock:
            return [x for x in self.buf if x[0] > seq]

    def stop(self):
        self.running = False
        self.join(timeout=2)
        self.cap.release()


# ---------------------------------------------------------------- 화면 판별
def is_flash(im):
    """배틀 진입 때의 하얀 화면"""
    return im.mean() > 240


def is_battle_textbox(im):
    """배틀 대사 상자 ("○○가 나타났다!")"""
    box = im[310:345, 60:560]
    mid = im[120:250, 100:540]
    sat = cv2.cvtColor(box, cv2.COLOR_BGR2HSV)[:, :, 1].mean()
    return box.mean() > 238 and sat < 15 and mid.mean() < PROFILE["textbox_mid_max"]


def is_command_menu(im):
    """배틀 명령 메뉴 (오른쪽 아래 빨간 '싸운다' + 바로 아래 초록 '포켓몬' 버튼).
    빨간 버튼만 보면 디아루가 포효 클로즈업의 붉은 하늘(0.54)을 메뉴로 착각해서
    초록 버튼도 같이 확인한다 (실제 메뉴 0.91, 다른 화면 0.001 이하)"""
    hsv = cv2.cvtColor(im[205:280, 512:632], cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    vivid = (s > 120) & (v > 120)
    red = (((h < 8) | (h > 170)) & vivid)[:36].mean()        # y 205~241
    green = ((h >= 40) & (h <= 80) & vivid)[45:].mean()      # y 250~280
    return red > 0.55 and green > 0.5


def is_fight_button(im):
    """오른쪽 위 빨간 '싸운다' 버튼만 확인 (스타팅 첫 배틀은 '포켓몬' 버튼이 없음).
    배틀 대사가 끝난 뒤에만 쓴다 (다른 화면의 붉은색과 헷갈리지 않게)"""
    hsv = cv2.cvtColor(im[205:241, 512:632], cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    return (((h < 8) | (h > 170)) & (s > 120) & (v > 120)).mean() > 0.5


def in_battle(im):
    """배틀이 시작됐다는 신호가 하나라도 보이면 True"""
    return is_flash(im) or is_battle_textbox(im) or is_command_menu(im)


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
HOME_REF  = cv2.imread(os.path.join(SCRIPT_DIR, "home_ref.png"), cv2.IMREAD_GRAYSCALE)
FIELD_REF = cv2.imread(os.path.join(SCRIPT_DIR, PROFILE["field_ref"]), cv2.IMREAD_GRAYSCALE)
# 바깥 필드(모부기 등)는 게임 속 시간에 따라 밝기·그림자가 바뀜 → 밝기를 맞춰서 비교하고,
# 리셋이 성공할 때마다 그때 도착 화면으로 기준을 갱신 (TARGET_DIR/field_ref_live.png)
FIELD_NORM = bool(PROFILE.get("field_norm"))
FIELD_ZMAD = 0.45  # 밝기 맞춘 차이: 정지 0.02~0.04, 한 칸 움직이면 0.5 이상, 아침 기준 vs 낮 화면 0.38
FIELD_LIVE = os.path.join(TARGET_DIR, "field_ref_live.png")
# 원래 기준(FIELD_REF)과 자동 갱신 기준(FIELD_REF_LIVE) 둘 다와 비교해서 더 작은 값을 씀.
# live 가 이상한 화면으로 갱신돼도 원래 기준으로 계속 인식되게 (2026-12-16 live 0.81 / 원래 0.65 로 5연속 실패)
FIELD_REF_LIVE = None
if FIELD_NORM and os.path.exists(FIELD_LIVE):
    _live = cv2.imread(FIELD_LIVE, cv2.IMREAD_GRAYSCALE)
    if _live is not None and FIELD_REF is not None and _live.shape == FIELD_REF.shape:
        FIELD_REF_LIVE = _live
FIELD_LIVE_MAX = 0.75   # live 로 저장하려면 도착 화면이 원래 기준과 이보다 가까워야 함
_field_seen = {"crop": None, "sign_ok": False}
# 보조 조건: 기준과 '비슷함'(< FIELD_ZMAD_LOOSE) + 화면이 FIELD_STILL_SEC 이상 멈춰 있음 → 도착으로 봄.
# 타이틀/검은 화면/로딩은 기준과 많이 달라서(1 이상) 걸리지 않음
FIELD_ZMAD_LOOSE = 0.75
FIELD_STILL_SEC = 1.0
FIELD_STILL_MAD = 1.5     # 연속 프레임 차이(그레이 평균, 160x90)가 이보다 작으면 '멈춤'
FIELD_MOVED_ZMAD = 0.25   # 도착 화면과 이만큼 달라지면 한 칸 움직인 것 (정지 0.02~0.04, 이동 0.5 이상)
HOME_MAD  = 8.0    # HOME 화면 아래쪽 아이콘 줄과의 차이가 이보다 작으면 HOME 화면
FIELD_MAD = 8.0    # 시작 위치 필드 화면과의 차이가 이보다 작으면 필드 도착


def home_diff(im):
    roi = cv2.cvtColor(im[250:306, 110:530], cv2.COLOR_BGR2GRAY)
    return float(cv2.absdiff(roi, HOME_REF).mean())


def is_home(im):
    """스위치 HOME 화면 (확인 창이 떠서 어두워진 상태는 아님)"""
    return home_diff(im) < HOME_MAD


def _zmad(a, r):
    """밝기·대비를 맞춘 뒤 평균 절대차 (z-점수)"""
    a = a.astype(np.float32)
    r = r.astype(np.float32)
    a = (a - a.mean()) / (a.std() + 1e-6)
    r = (r - r.mean()) / (r.std() + 1e-6)
    return float(np.abs(a - r).mean())


def field_crop(im):
    y0, y1, x0, x1 = PROFILE.get("field_roi", (180, 340, 40, 600))
    roi = cv2.cvtColor(im[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    return cv2.resize(roi, (FIELD_REF.shape[1], FIELD_REF.shape[0]), interpolation=cv2.INTER_AREA)


def _field_z(roi):
    """원래 기준과 live 기준 중 더 가까운 쪽의 밝기 맞춘 차이"""
    s = _zmad(roi, FIELD_REF)
    if FIELD_REF_LIVE is not None:
        s = min(s, _zmad(roi, FIELD_REF_LIVE))
    return s


def field_score(im):
    """시작 위치 기준 이미지와의 차이 (field_norm 이면 밝기 맞춘 z-점수, 아니면 그레이 평균 절대차)"""
    roi = field_crop(im)
    return _field_z(roi) if FIELD_NORM else float(cv2.absdiff(roi, FIELD_REF).mean())


def is_start_field(im):
    """세이브한 시작 위치 (디아루가: 창기둥, 한 칸 아래)"""
    if not FIELD_NORM:
        return field_score(im) < FIELD_MAD
    roi = field_crop(im)
    if _field_z(roi) < FIELD_ZMAD:
        s = sign_score(im)
        if s is not None and s >= SIGN_ZMAD:
            # 표지판이 설정된 대상은 표지판까지 맞아야 도착 (페이드 중 어두운 화면 0.18, 걷기 시작 0.20 을 거름)
            return False
        _field_seen["crop"] = roi
        _field_seen["sign_ok"] = s is not None
        return True
    return False


# 표지판: 주인공 옆 표지판이 보이면 입구로 봄 (대상 설정 field_sign_roi + field_sign_ref)
SIGN_ROI = PROFILE.get("field_sign_roi")
SIGN_REF = (cv2.imread(os.path.join(SCRIPT_DIR, PROFILE["field_sign_ref"]), cv2.IMREAD_GRAYSCALE)
            if PROFILE.get("field_sign_ref") else None)
# 모부기 입구(녹화 3회 + 2026-12-16 실패 화면): 입구 정지 0.04~0.08, 다른 시간대 그림자 0.21,
# 위로 한 칸 이동 후·타이틀·대사·배틀 0.75 이상. 표지판 판자만 잘라서 그림자 영향을 줄임
SIGN_ZMAD = 0.45
SIGN_STEADY_SEC = 0.6  # 표지판이 이 시간 이상 계속 맞으면 도착 (페이드 약 0.4초)
SIGN_MOVED = 0.6       # 표지판 차이가 이보다 크면 위로 움직인 것
SIGN_MIN_STD = 15.0   # 페이드 중 어두운 화면(편차 3~12)은 밝기를 맞추면 비슷해 보여서 제외 (입구 정지 36~44)


def sign_score(im):
    """표지판 영역과 표지판 기준 이미지의 밝기 맞춘 차이. 설정이 없으면 None, 화면이 너무 밋밋하면 9.9"""
    if SIGN_ROI is None or SIGN_REF is None:
        return None
    y0, y1, x0, x1 = SIGN_ROI
    roi = cv2.cvtColor(im[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    if roi.shape != SIGN_REF.shape:
        roi = cv2.resize(roi, (SIGN_REF.shape[1], SIGN_REF.shape[0]), interpolation=cv2.INTER_AREA)
    if float(roi.std()) < SIGN_MIN_STD:
        return 9.9
    return _zmad(roi, SIGN_REF)


def update_field_ref():
    """리셋이 판정까지 간 뒤에 호출: 마지막으로 확인한 도착 화면을 live 기준으로.
    도착 화면이 원래 기준과 충분히 비슷하고(< FIELD_LIVE_MAX) 표지판이 맞을 때만 저장"""
    global FIELD_REF_LIVE
    crop = _field_seen["crop"]
    sign_ok = _field_seen["sign_ok"] or SIGN_REF is None
    _field_seen["crop"] = None
    _field_seen["sign_ok"] = False
    if not FIELD_NORM or crop is None or not sign_ok:
        return
    if _zmad(crop, FIELD_REF) >= FIELD_LIVE_MAX:
        return
    FIELD_REF_LIVE = crop
    try:
        cv2.imwrite(FIELD_LIVE + ".tmp.png", crop)
        os.replace(FIELD_LIVE + ".tmp.png", FIELD_LIVE)
    except (OSError, cv2.error):
        pass


def target_colors(im):
    """포켓몬이 서 있는 영역의 색 비율 (main, alt).
    디아루가: main = 파랑(H 100~130), alt = 청록(H 75~99)"""
    y0, y1, x0, x1 = PROFILE["color_roi"]
    hsv = cv2.cvtColor(im[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    vivid = (s > 70) & (v > 60)
    lo, hi = PROFILE["color_main"]
    main = float(((h >= lo) & (h <= hi) & vivid).mean())
    lo, hi = PROFILE["color_alt"]
    alt = float(((h >= lo) & (h <= hi) & vivid).mean())
    return main, alt


def watch_encounter(grabber, arm_time, timeout):
    """하얀 화면 -> "나타났다!" -> 다음 대사까지의 시간과 포켓몬 색을 측정.
    반환: (측정값 dict 또는 None, 저장할 화면, 실패 이유)
    실패 이유: "no_flash" = 배틀이 시작되지 않음 / "no_box" = 배틀은 시작됐는데 대사를 못 찾음
    측정값의 delta2가 None이면 다음 대사를 못 찾은 것 (이로치 의심)"""
    last_seq = 0
    t_flash = t_box = t_gap = t_box2 = None
    colors = []
    shot = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        check_flags()
        frames = grabber.frames_after(last_seq)
        if not frames:
            time.sleep(0.02)
            continue
        for seq, t, im in frames:
            last_seq = seq
            if t < arm_time or t_box2 is not None:
                continue
            if t_flash is None and t_box is None:
                shot = im
                if is_flash(im):
                    t_flash = t
                elif is_battle_textbox(im):
                    # 하얀 화면을 놓쳤지만 "나타났다!" 대사는 잡음
                    t_box = t
                    shot = im.copy()
                    colors.append(target_colors(im))
                elif is_command_menu(im):
                    return None, im.copy(), "no_box"   # 대사를 다 놓침
            elif t_box is None:
                shot = im
                if t - t_flash > 1.0 and is_battle_textbox(im):
                    t_box = t
                    shot = im.copy()
                    colors.append(target_colors(im))
                elif is_command_menu(im):
                    return None, im.copy(), "no_box"
            else:
                box = is_battle_textbox(im)
                if len(colors) < 3 and box:
                    colors.append(target_colors(im))
                if t_gap is None:
                    if not box:
                        t_gap = t          # "나타났다!" 대사가 닫힘
                elif box:
                    t_box2 = t             # 다음 대사가 뜸
        if t_box2 is not None:
            break
        if t_box is not None and time.monotonic() - t_box > NEXT_BOX_TIMEOUT:
            break

    if t_flash is None and t_box is None:
        return None, shot, "no_flash"
    if t_box is None:
        return None, shot, "no_box"
    return {
        "delta": (t_box - t_flash) if t_flash is not None else None,
        "delta2": (t_box2 - t_box) if t_box2 is not None else None,
        "blue": statistics.median(c[0] for c in colors[:3]),
        "teal": statistics.median(c[1] for c in colors[:3]),
    }, shot, None


STARTER_MENU_TIMEOUT = 10.0   # "가랏! 모부기!" 뒤 이 시간 안에 '싸운다'가 안 뜨면 의심


def watch_starter(grabber, arm_time, timeout):
    """스타팅용: 하얀 화면 -> "야생 찌르꼬가 나타났다!"(대사1) -> "가랏! 모부기!"(대사2) -> '싸운다' 버튼.
    이로치 반짝임은 내 포켓몬이 나온 뒤라 대사2 -> 메뉴 시간이 늘어난다.
      delta  = 대사1 -> 대사2 (일반 약 2.2초)
      delta2 = 대사2 -> 메뉴 (일반 약 4.55초, 이로치면 반짝임만큼 늘어남)
    색(blue/teal 칸)은 메뉴가 뜬 순간 내 포켓몬 영역의 색 비율 (기록용)"""
    last_seq = 0
    t_flash = t_box1 = t_gap = t_box2 = t_menu = None
    colors, shot = [], None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        check_flags()
        frames = grabber.frames_after(last_seq)
        if not frames:
            time.sleep(0.02)
            continue
        for seq, t, im in frames:
            last_seq = seq
            if t < arm_time or t_menu is not None:
                continue
            shot = im
            box = is_battle_textbox(im)
            if t_flash is None and t_box1 is None:
                if is_flash(im):
                    t_flash = t
                elif box:
                    t_box1 = t
                elif is_command_menu(im) or is_fight_button(im):
                    return None, im.copy(), "no_box"   # 이전 배틀로 이어서 켜졌거나 대사를 놓침
            elif t_box1 is None:
                if t - t_flash > 1.0 and box:
                    t_box1 = t
            elif t_box2 is None:
                if t_gap is None:
                    if not box:
                        t_gap = t
                elif box:
                    t_box2 = t
            elif not box and is_fight_button(im):
                t_menu = t
                shot = im.copy()
                colors.append(target_colors(im))
        if t_menu is not None:
            # 색은 메뉴가 뜬 뒤 몇 프레임 더 모아서 중앙값
            end = time.monotonic() + 0.3
            while time.monotonic() < end:
                time.sleep(0.05)
            for _, t, im in grabber.frames_after(last_seq)[:4]:
                colors.append(target_colors(im))
            break
        if t_box2 is not None and time.monotonic() - t_box2 > STARTER_MENU_TIMEOUT:
            break
        if t_box1 is not None and t_box2 is None and time.monotonic() - t_box1 > 8.0:
            break

    if t_flash is None and t_box1 is None:
        return None, shot, "no_flash"
    if t_box2 is None:
        return None, shot, "no_box"
    cols = colors or [(0.0, 0.0)]
    return {
        "delta": t_box2 - t_box1,
        "delta2": (t_menu - t_box2) if t_menu is not None else None,
        "blue": statistics.median(c[0] for c in cols),
        "teal": statistics.median(c[1] for c in cols),
    }, (shot if shot is not None else None), None


# ---------------------------------------------------------------- 기준값
def load_history():
    try:
        with open(BASE_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return []


def save_history(hist):
    write_file(BASE_FILE, json.dumps(hist[-HISTORY:]))


def baseline(hist):
    base = dict(DEFAULT_BASE)
    recent = hist[-HISTORY:]
    for k in base:
        vals = [h[k] for h in recent if h.get(k) is not None]
        if len(vals) >= 3:
            base[k] = statistics.median(vals)
    return base


def judge(m, base):
    reasons = []
    if m["delta2"] is None:
        reasons.append("no_next_text")
    elif m["delta2"] > base["delta2"] + DELTA_MARGIN:
        reasons.append(f"sparkle+{m['delta2'] - base['delta2']:.2f}s")
    if m["delta"] is not None and m["delta"] > base["delta"] + DELTA_MARGIN:
        reasons.append(f"late+{m['delta'] - base['delta']:.2f}s")
    if PROFILE["color_check"]:
        if BLUE_DROP is not None and m["blue"] < base["blue"] * BLUE_DROP:
            reasons.append("blue_down")
        if m["teal"] > base["teal"] + TEAL_RISE:
            reasons.append("teal_up")
    return reasons


def log_result(count, m, result):
    new = not os.path.exists(LOG_FILE)
    with open(LOG_FILE, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["count", "time", "delta", "blue", "teal", "result",
                        "delta2"])
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if m:
            d2 = "" if m["delta2"] is None else f"{m['delta2']:.2f}"
            d1 = "" if m["delta"] is None else f"{m['delta']:.2f}"
            w.writerow([count, now, d1, f"{m['blue']:.3f}",
                        f"{m['teal']:.3f}", result, d2])
        else:
            w.writerow([count, now, "", "", "", result])
    os.chmod(LOG_FILE, 0o666)


CLIP_SEC = 20.0   # 이로치 의심·인식 실패 때 남기는 영상 길이 (멈추기 직전 몇 초)
CLIP_FPS = 30


RECORDS_FILE = f"{HOME_DIR}/bdsp_shiny_records.json"   # 웹의 '이로치 기록'과 같은 파일
RECORDS_DIR = f"{HOME_DIR}/bdsp_shiny_records"


def add_shiny_record(label, count, shot_path, note=""):
    """이로치 기록에 자동으로 추가 (사진 복사, 영상은 다 만들어지면 save_clip 이 복사).
    돌려주는 값: 영상을 복사해 둘 경로"""
    now = datetime.datetime.now()
    stem = f"{now:%Y%m%d_%H%M%S}_{TARGET}_{count}"
    os.makedirs(RECORDS_DIR, exist_ok=True)
    img = None
    if shot_path and os.path.exists(shot_path):
        img = stem + ".jpg"
        shutil.copyfile(shot_path, os.path.join(RECORDS_DIR, img))
    try:
        with open(RECORDS_FILE) as f:
            recs = json.load(f)
    except (OSError, ValueError):
        recs = []
    recs.append({"target": TARGET, "machine": MACHINE_ID, "label": label, "count": count,
                 "time": now.strftime("%Y-%m-%d %H:%M"), "img": img,
                 "clip": stem + ".mp4", "note": note})
    tmp = RECORDS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(recs, f, ensure_ascii=False, indent=1)
    os.replace(tmp, RECORDS_FILE)
    return os.path.join(RECORDS_DIR, stem + ".mp4")


def save_clip(grabber, shot_path, also=None):
    """멈추기 직전 장면을 사진과 같은 이름의 .mp4 로 저장 (백그라운드, 웹에서 재생)"""
    frames = grabber.clip_frames()
    if not shot_path or len(frames) < 10:
        return
    out = os.path.splitext(shot_path)[0] + ".mp4"
    fps = (len(frames) - 1) / max(0.5, frames[-1][0] - frames[0][0])

    def run():
        tmp = out + ".tmp.mp4"
        try:
            p = subprocess.Popen(
                ["ffmpeg", "-loglevel", "error", "-y", "-f", "image2pipe", "-c:v", "mjpeg",
                 "-framerate", f"{fps:.3f}", "-i", "-", "-c:v", "libx264", "-preset", "veryfast",
                 "-crf", "23", "-pix_fmt", "yuv420p", "-movflags", "+faststart", tmp],
                stdin=subprocess.PIPE)
            for _, jpg in frames:
                p.stdin.write(jpg)
            p.stdin.close()
            if p.wait(timeout=120) == 0:
                os.chmod(tmp, 0o666)
                os.replace(tmp, out)
                print(f"  장면 영상 저장: {out}")
                if also:
                    shutil.copyfile(out, also)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"  (장면 영상 저장 실패: {e})")

    threading.Thread(target=run, daemon=True).start()


def save_shot(count, im, tag):
    if im is None:
        return None
    os.makedirs(SHOT_DIR, exist_ok=True)
    os.chmod(SHOT_DIR, 0o777)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = f"{SHOT_DIR}/{stamp}_{count}_{tag}.jpg"
    cv2.imwrite(path, im)
    os.chmod(path, 0o666)
    return path


# ---------------------------------------------------------------- 컨트롤러
class Pad:
    """스위치 컨트롤러. 연결이 끊기면 자동으로 다시 연결하고 Reconnected 발생.
    실제 입력은 bdsp_pad 의 백엔드(NXBT 직접 / Pi 원격)가 한다"""

    def __init__(self):
        if PAD_URL:
            token = bdsp_pad.read_token(PAD_TOKEN_FILE)
            if not token:
                raise RuntimeError(f"{PAD_TOKEN_FILE} 가 없어요 (Pi 컨트롤러 서버 비밀값).")
            self.ctl = bdsp_pad.RemoteController(PAD_URL, token)
            print(f"Pi 컨트롤러 서버({PAD_URL})에 연결하는 중...")
            if not self._wait_remote():
                raise QuitRequested
        else:
            self.ctl = bdsp_pad.NxbtController(
                log=print, should_quit=lambda: os.path.exists(QUIT_FILE),
                on_pairing=lambda: set_state("pairing"))
            if not self.ctl.connect(first=True):
                if os.path.exists(QUIT_FILE):
                    raise QuitRequested
                raise RuntimeError("스위치와 연결하지 못했어요. 로그의 오류를 확인하세요.")

    WAITING = ("connected", "pairing", "connecting", "initializing", "reconnecting",
               "starting")

    PAD_STUCK_SEC = 90       # 연결 대기 상태가 이만큼 계속되면 블루투스 초기화 + Pi 컨트롤러 프로그램 재시작
    PAD_RESTART_GAP = 600    # 다시 켜기는 이 간격 안에 한 번만
    _stuck_since = None
    _last_restart = 0.0

    def _recover_remote(self, warned):
        """Pi 쪽 컨트롤러가 멈췄거나 끊겼을 때 (2026-12-19: crashed 때 프로그램 재시작만으로는
        안 풀리고 블루투스 초기화가 필요했던 적이 있어서 순서를 바꿈):
          1) 짧게(20초) 자동 재연결
          2) 안 되면 블루투스 초기화 + Pi 컨트롤러 프로그램 재시작 → 예전 스위치에 자동 연결
          3) 그걸 하고도(10분 안) 안 되면 재연결을 더 길게 → 새 페어링 요청 + 알림
        연결 대기 상태(connecting 등)로 PAD_STUCK_SEC 넘게 머물러도 2) 를 함.
        반환: 알림을 보냈는지"""
        st = self.ctl.state()
        now = time.monotonic()
        if st == "connected":
            self._stuck_since = None
            return warned
        if self._stuck_since is None:
            self._stuck_since = now
        if st == "unreachable":
            if not warned:
                notify("Pi 컨트롤러 통신 끊김",
                       "Pi 컨트롤러 서버와 통신이 안 돼요. 계속 시도하는 중이에요.",
                       "high", "warning")
            time.sleep(5)
            return True
        can_restart = now - self._last_restart > self.PAD_RESTART_GAP

        def restart(why):
            print(f"  !! {why} 블루투스를 초기화하고 Pi 컨트롤러 프로그램을 다시 켤게요.")
            self._last_restart = time.monotonic()
            self._stuck_since = None
            try:
                self.ctl.restart_service(bt=True)
            except bdsp_pad.PadError as e:
                print(f"  !! 재시작 요청 실패: {e}")
            time.sleep(25)     # 블루투스 초기화 + 다시 켜지고 예전 스위치에 자동 연결할 시간

        if st in self.WAITING:
            if can_restart and now - self._stuck_since > self.PAD_STUCK_SEC:
                restart(f"연결 대기({st})가 {self.PAD_STUCK_SEC}초 넘게 안 끝나요.")
            else:
                time.sleep(1)
            return warned
        print(f"  !! Pi 컨트롤러 상태 {st}. 다시 연결해 볼게요.")
        if self.ctl.reconnect(20.0 if can_restart else RECONNECT_TIMEOUT):
            return warned
        if can_restart:
            restart("자동 재연결이 안 돼요.")
            return warned
        print("  !! 블루투스 초기화 후에도 재연결 실패. 새 페어링을 요청해요 (스위치에서 그립/순서 변경 화면 필요).")
        try:
            self.ctl.pair()
        except bdsp_pad.PadError as e:
            print(f"  !! 페어링 요청 실패: {e}")
        set_state("pairing")
        if not warned:
            notify("스위치 연결 필요",
                   "블루투스를 초기화해도 컨트롤러가 다시 연결되지 않아요. 스위치에서 "
                   "'설정 > 컨트롤러와 액세서리 > 그립/순서 변경' 화면을 열어 주세요.",
                   "high", "warning")
        return True

    def _wait_remote(self):
        """Pi 쪽이 스위치와 연결될 때까지 대기 (멈춘 상태면 재연결/페어링 요청)"""
        last = None
        warned = False
        while not os.path.exists(QUIT_FILE):
            st = self.ctl.state()
            if st == "connected":
                self._stuck_since = None
                return True
            if st != last:
                print(f"  ...Pi 컨트롤러 상태: {st}")
                set_state("pairing" if st == "pairing" else "connecting")
                last = st
            warned = self._recover_remote(warned)
        return False

    def ensure(self):
        """연결 상태 확인. 끊겼으면 다시 연결하고 Reconnected 발생"""
        st = self.ctl.state()
        if st == "connected":
            return
        if st == "unreachable":
            print("  !! Pi 컨트롤러 서버와 통신이 안 돼요. 버튼을 보내지 않고 기다려요.")
        else:
            print(f"  !! 스위치 연결이 끊겼어요 (상태: {st}). 다시 연결하는 중...")
        set_state("reconnecting")
        warned = False
        while True:
            if os.path.exists(QUIT_FILE):
                raise QuitRequested
            st = self.ctl.state()
            if st == "connected":
                self._stuck_since = None
                break
            if PAD_URL:
                warned = self._recover_remote(warned)
                continue
            if self.ctl.reconnect(RECONNECT_TIMEOUT):
                break
            if not warned:
                notify("스위치 연결 끊김" if st != "unreachable" else "Pi 컨트롤러 통신 끊김",
                       "자동 재연결이 잘 안 되고 있어요. 계속 시도하는 중이에요.",
                       "high", "warning")
                warned = True
            if st == "unreachable":
                time.sleep(5)
        print("  재연결 성공! 이번 리셋을 처음부터 다시 할게요.")
        set_state("running")
        time.sleep(2)
        raise Reconnected

    def press(self, button, after=0.5, down=0.1):
        check_flags()
        self.ensure()
        try:
            self.ctl.press(button, down=down)
        except bdsp_pad.PadError as e:
            # 눌렸는지 알 수 없음 -> 이번 리셋은 처음부터 (화면 확인 흐름이라 안전)
            print(f"  !! 버튼 전송 실패: {e}")
            self.ensure()
            raise Reconnected
        wait(after)


_disk_warned = False


def save_encounter(count, im, tag):
    """"○○가 나타났다!" 순간 화면을 날짜별 폴더에 저장 (전부 보관)"""
    global _disk_warned
    if im is None:
        return
    free_mb = shutil.disk_usage(HOME_DIR).free / (1024 * 1024)
    if free_mb < MIN_FREE_MB:
        if not _disk_warned:
            print(f"  !! 저장 공간이 {free_mb:.0f}MB밖에 안 남아서 {LABEL} 사진 저장을 멈춰요.")
            notify("저장 공간 부족",
                   f"SD카드 남은 공간이 {free_mb:.0f}MB예요. {LABEL} 사진 저장을 멈췄어요. "
                   "매크로는 계속 돌아가요.", "high", "floppy_disk")
            _disk_warned = True
        return
    day = datetime.datetime.now().strftime("%Y%m%d")
    folder = f"{PHOTO_DIR}/{day}"
    if not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
        os.chmod(PHOTO_DIR, 0o777)
        os.chmod(folder, 0o777)
    stamp = datetime.datetime.now().strftime("%H%M%S")
    path = f"{folder}/{count:06d}_{stamp}_{tag}.jpg"
    cv2.imwrite(path, im, [cv2.IMWRITE_JPEG_QUALITY, 85])
    os.chmod(path, 0o666)


# ---------------------------------------------------------------- 매크로
class FlashWatcher:
    """새로 들어온 프레임만 확인해서 배틀이 시작됐는지 확인
    (하얀 화면, 배틀 대사 상자, 명령 메뉴 중 하나라도 보이면 시작된 것)"""

    def __init__(self, grabber, t0):
        self.grabber, self.t0, self.last_seq = grabber, t0, 0

    def seen(self):
        for seq, t, im in self.grabber.frames_after(self.last_seq):
            self.last_seq = seq
            if t >= self.t0 and in_battle(im):
                return True
        return False


def wait_for(grabber, pred, timeout):
    """지금부터 들어오는 화면 중 pred를 만족하는 게 timeout초 안에 나오면 True"""
    last = grabber.current_seq()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        check_flags()
        for seq, t, im in grabber.frames_after(last):
            last = seq
            if pred(im):
                return True
        time.sleep(0.05)
    return False


def go_home(pad, grabber):
    """어떤 화면에서든 HOME 화면으로"""
    for _ in range(4):
        if wait_for(grabber, is_home, 0.6):
            return
        pad.press(B.HOME, after=0)
        if wait_for(grabber, is_home, 3.0):
            return
    raise CycleFailed("HOME 화면으로 가지 못함")


# ---- 종료할 때 스위치를 '잡는 방법/순서 변경' 화면으로 (2026-12-16 실기 확인)
# HOME 아래 아이콘 줄 (스위치 2): Online, 게임챗, 뉴스, eShop, 앨범, 나눔 통신, 컨트롤러, ...
HOME_ICON_X = (137, 183, 221, 263, 303, 343, 383, 423, 461, 501)
HOME_ICON_Y = 277
HOME_ICON_BASE = (129, 53, 53, 53, 53, 53, 52, 52, 52, 52)   # 아무것도 안 골랐을 때 테두리 밝기
CONTROLLERS_ICON = 6
_IY, _IX = np.mgrid[0:AN_H, 0:AN_W]
ICON_RINGS = [(np.hypot(_IX - x, _IY - HOME_ICON_Y) > 14) & (np.hypot(_IX - x, _IY - HOME_ICON_Y) < 18)
              for x in HOME_ICON_X]
GRIP_REF = cv2.imread(os.path.join(os.path.dirname(os.path.abspath(__file__)), "grip_ref.png"),
                      cv2.IMREAD_GRAYSCALE)


def home_icon_selected(im):
    """HOME 아래 아이콘 줄에서 골라진 아이콘 번호 (골라진 아이콘은 테두리가 밝아짐: +16~35). 없으면 None"""
    v = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)[:, :, 2]
    rise = [float(v[r].mean()) - b for r, b in zip(ICON_RINGS, HOME_ICON_BASE)]
    i = int(np.argmax(rise))
    return i if rise[i] > 10 else None


def is_grip_screen(im):
    """'사용하려는 컨트롤러의 L + R 을 눌러 주십시오' 화면 (칸 4개)"""
    if GRIP_REF is None:
        return False
    g = cv2.resize(cv2.cvtColor(im[100:300, 40:600], cv2.COLOR_BGR2GRAY), (140, 50),
                   interpolation=cv2.INTER_AREA)
    return float(cv2.absdiff(g, GRIP_REF).mean()) < 10


PAD_REFRESH_SEC = 12 * 3600   # Pi 컨트롤러 프로그램(NXBT)을 이 간격마다 새로 켬 (하루 넘게 돌면 굳은 적 있음)


def refresh_pad(pad, grabber):
    """리셋과 리셋 사이에: 그립/순서 변경 화면으로 옮겨 연결을 끊고 → Pi 컨트롤러 프로그램 재시작
    → 그 화면에서 자동으로 다시 연결 (그립 화면에서 재연결되는 것은 실기 확인함)"""
    print("  12시간이 지나서 블루투스를 초기화하고 Pi 컨트롤러 프로그램을 새로 켤게요.")
    try:
        park_at_grip(pad, grabber)
    except (CycleFailed, bdsp_pad.PadError) as e:
        print(f"  (그립 화면으로 못 옮김: {e}. 그대로 다시 켤게요)")
    try:
        pad.ctl.restart_service(bt=True)
    except bdsp_pad.PadError as e:
        print(f"  !! 재시작 요청 실패: {e}")
        return
    time.sleep(25)
    if pad._wait_remote():
        print("  다시 연결됨.")
        set_state("running")
    else:
        raise QuitRequested


def park_at_grip(pad, grabber):
    """매크로를 끝낼 때 HOME → 컨트롤러 → 잡는 방법/순서 변경 화면까지 이동.
    이 화면에 들어가면 스위치가 컨트롤러 연결을 끊고, 다음 시작 때 바로 다시 페어링할 수 있음.
    게임 화면에서 A 를 누르지 않도록 HOME 화면이 확인된 뒤에만 방향키/A 를 누른다.
    끝내는 중이라 연결이 끊겨도 다시 연결하지 않고 그만둔다 (Pad.press 대신 직접 보냄)."""
    if pad.ctl.state() != "connected":
        raise CycleFailed("컨트롤러가 연결되어 있지 않음")

    def press(button, after):
        pad.ctl.press(button, down=0.1)
        time.sleep(after)

    for _ in range(3):      # 이미 HOME 이면 누르지 않음 (HOME 에서 HOME 을 누르면 게임으로 돌아감)
        if wait_for(grabber, is_home, 0.6):
            break
        press(B.HOME, 0)
        if wait_for(grabber, is_home, 3.0):
            break
    else:
        raise CycleFailed("HOME 화면으로 가지 못함")
    for _ in range(14):
        sel = {"i": None}

        def look(im):
            sel["i"] = home_icon_selected(im)
            return True

        wait_for(grabber, look, 1.0)
        if not wait_for(grabber, is_home, 0.5):
            raise CycleFailed("HOME 화면이 아님")
        i = sel["i"]
        if i is None:
            press(B.DPAD_DOWN, 0.5)     # 게임 칸 → 아이콘 줄 (맨 왼쪽)
        elif i < CONTROLLERS_ICON:
            press(B.DPAD_RIGHT, 0.4)
        elif i > CONTROLLERS_ICON:
            press(B.DPAD_LEFT, 0.4)
        else:
            break
    else:
        raise CycleFailed("컨트롤러 아이콘을 고르지 못함")
    press(B.A, 0)                      # 컨트롤러 메뉴 (첫 줄이 '잡는 방법/순서 변경')
    if not wait_for(grabber, lambda im: not is_home(im), 3.0):
        raise CycleFailed("컨트롤러 메뉴가 열리지 않음")
    wait_for(grabber, lambda im: False, 1.0)
    press(B.A, 0)
    if not wait_for(grabber, is_grip_screen, 4.0):
        raise CycleFailed("잡는 방법/순서 변경 화면이 아님")


def close_game(pad, grabber):
    """HOME 화면에서 게임 종료. 게임이 안 켜져 있으면 그냥 넘어감"""
    for _ in range(2):   # X가 씹혔을 수도 있어서 한 번 더 확인
        pad.press(B.X, after=0)
        # 게임이 켜져 있으면 종료 확인 창이 떠서 HOME 화면이 가려짐
        diffs = []

        def dialog(im):
            d = home_diff(im)
            diffs.append(d)
            return d >= HOME_MAD

        if wait_for(grabber, dialog, 1.5):
            print(f"  종료 확인 창 감지 (HOME 화면과의 차이 {max(diffs):.1f})")
            for _ in range(3):
                pad.press(B.A, after=0)
                if wait_for(grabber, is_home, 5.0):
                    return
            raise CycleFailed("게임 종료 확인 창에서 진행이 안 됨")
    # 두 번 눌러도 확인 창이 안 뜨면 게임이 이미 꺼져 있는 것


def launch_game(pad, grabber):
    """HOME 화면에서 게임 실행 (HOME 화면을 벗어날 때까지 A).
    새로 켜지면 로고가 나오기 전에 화면이 어두워지는데, 이게 안 보이면
    게임이 종료되지 않고 이전 상태로 이어서 켜진 것이라 실패로 처리"""
    for _ in range(3):
        pad.press(B.A, after=0)
        if wait_for(grabber, lambda im: not is_home(im), 3.0):
            break
    else:
        raise CycleFailed("게임이 실행되지 않음")

    # 사용자 선택 화면이 뜰 수 있어서 어두워질 때까지 1초마다 A.
    # 단 배틀 화면이 보이면(이어서 켜짐) A 를 누르지 않고 바로 실패 처리
    hit = {"battle": False}

    def dark(im):
        # 하얀 화면 판별은 빼고 (사용자 선택 화면이 밝을 수 있음) 배틀 대사/메뉴만 봄
        if is_battle_textbox(im) or is_command_menu(im):
            hit["battle"] = True
            return True
        return im.mean() < 20

    end = time.monotonic() + 12.0
    while time.monotonic() < end:
        if wait_for(grabber, dark, LAUNCH_A_GAP):
            if hit["battle"]:
                raise CycleFailed("게임이 종료되지 않고 이어서 켜짐 (배틀 화면)")
            return
        pad.press(B.A, after=0)
    raise CycleFailed("게임이 새로 시작되지 않음 (이전 상태로 이어서 켜진 듯)")


class StillTracker:
    """화면이 얼마나 오래 멈춰 있는지 (연속 프레임 차이가 FIELD_STILL_MAD 미만이 이어진 시간)"""

    def __init__(self):
        self.prev = None
        self.since = None
        self.sign_since = None   # 표지판이 계속 맞기 시작한 시각 (arrived_at_field)

    def update(self, im):
        now = time.monotonic()
        small = cv2.resize(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), (160, 90), interpolation=cv2.INTER_AREA)
        if self.prev is None or float(cv2.absdiff(small, self.prev).mean()) >= FIELD_STILL_MAD:
            self.since = now
        self.prev = small
        return now - self.since


def arrived_at_field(im, still):
    """필드 도착 판단. 기준 이미지와 같거나(< FIELD_ZMAD),
    field_norm 대상이면 '비슷함 + 1초 이상 정지'(그리고 표지판 설정이 있으면 표지판 확인)도 도착으로 봄"""
    if is_start_field(im):
        return "match"
    if not FIELD_NORM:
        return None
    sign = sign_score(im)
    if sign is not None:
        # 표지판이 있는 대상: 화면 전체 정지 대신 '표지판이 제자리에 SIGN_STEADY_SEC 이상' 을 봄.
        # 구름 그림자가 필드를 천천히 지나가서 화면 전체 차이는 0.37~0.90 을 오가고 정지 판정도 안 됨 (2026-12-16 01:39~)
        now = time.monotonic()
        if sign >= SIGN_ZMAD:
            still.sign_since = None
            return None
        if still.sign_since is None:
            still.sign_since = now
        secs = now - still.sign_since
        roi = field_crop(im)
        score = _field_z(roi)
        if secs < SIGN_STEADY_SEC or score >= FIELD_ZMAD_LOOSE + 0.25:
            return None
        _field_seen["crop"] = roi
        _field_seen["sign_ok"] = True
        return f"표지판 {sign:.2f} {secs:.1f}초 유지, 차이 {score:.2f}"
    secs = still.update(im)
    if secs < FIELD_STILL_SEC:
        return None
    roi = field_crop(im)
    score = _field_z(roi)
    if score >= FIELD_ZMAD_LOOSE:
        return None
    _field_seen["crop"] = roi
    _field_seen["sign_ok"] = False
    return f"정지 {secs:.1f}초, 차이 {score:.2f}"


def title_to_field(pad, grabber):
    """타이틀 -> 이어서 하기 -> 필드 도착까지 A. 도착하면 바로 멈춤"""
    end = time.monotonic() + TITLE_TIMEOUT
    still = StillTracker()
    while time.monotonic() < end:
        hit = {"field": None, "battle": False}

        def check(im):
            if in_battle(im):
                hit["battle"] = True
                return True
            hit["field"] = arrived_at_field(im, still)
            return hit["field"] is not None

        if wait_for(grabber, check, TITLE_A_GAP):
            if hit["battle"]:
                # 게임이 새로 켜진 게 아니라 이전 상태(배틀)로 돌아간 것
                raise CycleFailed("게임이 종료되지 않고 이어서 켜짐")
            if hit["field"] != "match":
                print(f"  필드 도착 (보조 조건: {hit['field']})")
            wait_for(grabber, lambda im: False, 0.5)   # 화면 안정화
            return
        pad.press(B.A, after=0)
    try:
        last = grabber.frames_after(0)[-1][2]
        sc = sign_score(last)
        print(f"  도착 실패 당시 기준과의 차이 {field_score(last):.2f}"
              + ("" if sc is None else f", 표지판 {sc:.2f}"))
    except (IndexError, cv2.error):
        pass
    raise CycleFailed("필드에 도착하지 못함")


def moved_from_field(im):
    """위로 한 칸 이동했는지: 도착 때 본 화면에서 충분히 달라졌는지"""
    arrived = _field_seen["crop"]
    if not FIELD_NORM or arrived is None:
        return not is_start_field(im)
    sign = sign_score(im)
    if sign is not None:
        # 표지판이 있으면 표지판이 밀려났는지로 봄 (걷기 시작 0.77, 한 칸 뒤 1.06 / 입구 0.0~0.21).
        # 필드 전체 비교는 구름 그림자 때문에 가만히 있어도 바뀔 수 있음
        return sign > SIGN_MOVED
    return _zmad(field_crop(im), arrived) > FIELD_MOVED_ZMAD


STARTER_A_GAP = 0.1      # 스타팅: 대사를 넘기는 A 간격 (2026-12-17 사용자 요청: 대사는 기다리지 말고 계속 A. 예전 1.2 → 0.35)
STARTER_A_DOWN = 0.06    # 그때 A 를 누르고 있는 시간 (누르기 한 번에 Pi 왕복 포함 약 0.2초)
STARTER_TIMEOUT = 150.0  # 게임 실행 후 배틀 시작까지 최대 시간


def yes_no_cursor(im):
    """"이 포켓몬으로 하겠습니까?" 의 예/아니요 창. 커서 위치 "yes"/"no", 창이 없으면 None.
    창: 흰 상자 [232:278, 470:526] (밝기 238, 채도 5). 커서(▶)는 예 줄 [236:252] / 아니요 줄 [256:272], x 452~468.
    녹화 3회: 처음엔 아니요(0.22), ↑ 한 번이면 예(0.20). 하얀 화면(255)은 커서가 없어 None"""
    box = im[232:278, 470:526]
    if float(cv2.cvtColor(box, cv2.COLOR_BGR2GRAY).mean()) < 220:
        return None
    if float(cv2.cvtColor(box, cv2.COLOR_BGR2HSV)[:, :, 1].mean()) > 20:
        return None
    g = cv2.cvtColor(im[236:272, 452:468], cv2.COLOR_BGR2GRAY)
    yes = float((g[:16] < 90).mean())
    no = float((g[20:] < 90).mean())
    if yes > 0.1 and no < 0.05:
        return "yes"
    if no > 0.1 and yes < 0.05:
        return "no"
    return None


STARTERS = ("turtwig", "chimchar", "piplup")   # 가방 안 왼쪽부터 (모부기 → 불꽃숭이 → 팽도리)
_YY, _XX = np.mgrid[0:AN_H, 0:AN_W]
_R = np.hypot(_XX - 320, _YY - 145)
STARTER_RING = (_R > 122) & (_R < 134) & (_YY < 285)   # 확인 화면 가운데 원의 테두리


def starter_shown(im):
    """"이 포켓몬으로 하겠습니까?" 화면의 원 테두리 색으로 어떤 스타팅인지.
    모부기 = 초록(녹화 3회: 색상 45~75 가 91%). 불꽃숭이 = 빨강/주황, 팽도리 = 파랑 (타입 색, 실기 확인 필요)"""
    hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
    h = hsv[:, :, 0][STARTER_RING]
    m = (hsv[:, :, 1][STARTER_RING] > 90) & (hsv[:, :, 2][STARTER_RING] > 90)
    if m.mean() < 0.4:
        return None
    h = h[m]
    green = ((h >= 40) & (h <= 80)).mean()
    red = ((h <= 20) | (h >= 160)).mean()
    blue = ((h >= 90) & (h <= 130)).mean()
    best = max((green, "turtwig"), (red, "chimchar"), (blue, "piplup"))
    return best[1] if best[0] > 0.6 else None


STARTER_BAG_GAP = 1.0   # 가방이 열린 뒤에는 천천히 (빠른 A 가 예/아니요 창이 뜨는 순간 '아니요'를 누름)


def is_bag_open(im):
    """스타팅 가방(과 확인 창) 장면: 화면 양옆 세로 띠가 잔디로 가득.
    낮 잔디는 색상 28~50, 밤에는 65~69 로 푸르고 어두워져서 28~75·명도 60 이상으로 봄.
    양옆 잔디 비율(둘 중 작은 값): 가방·확인 창 0.89~0.91 (낮 녹화 3회, 밤 실기),
    다른 장면 낮 0.74 이하 / 밤 0.65 이하 (2026-12-17 밤에 예전 기준(위쪽 포함, 색상 28~50)이 0 이 돼서 가방을 못 알아봄).
    입구도 그늘·구름 때 양옆이 0.85~0.89 까지 올라가서, 가운데([60:300, 200:440])에 잔디가 적은지(< 0.35)도 봄:
    가방·확인 창 0.00~0.22, 입구·이동 화면 0.53 이상"""
    h = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)

    def grass(x):
        return float(((x[..., 0] >= 28) & (x[..., 0] <= 75) & (x[..., 1] > 100) & (x[..., 2] > 60)).mean())

    return min(grass(h[:, 0:80]), grass(h[:, 560:640])) > 0.82 and grass(h[60:300, 200:440]) < 0.35


def starter_to_battle(pad, grabber):
    """스타팅: (입구에서 위로 한 칸 이동한 뒤) 라이벌 대사 -> 호수 이벤트 -> 가방 -> 확인 창 -> 배틀.
    가방 커서는 처음에 모부기. 확인 창("이 포켓몬으로 하겠습니까?")의 원 색으로 지금 고른 포켓몬을 보고
      - 원하는 포켓몬이면: 커서가 '아니요'(기본)면 ↑, '예'가 확인될 때만 A
      - 다른 포켓몬이면: '아니요'에서 A 로 돌아간 뒤 → / ← 로 옮겨서 다시 A
    대사는 A 로 넘기고, 배틀 신호(하얀 화면/배틀 대사/메뉴)가 보이는 즉시 버튼을 멈춘다."""
    want = PROFILE.get("starter", "turtwig")
    arm_time = time.monotonic()
    state = {"seq": grabber.current_seq(), "battle": False, "yn": None, "mon": None, "bag": False,
             "prompts": 0, "last_yn": 0.0}
    recent = []
    trace = []         # 가방 이후 누른 버튼 기록 (확인 창이 여러 번 뜨면 로그로 남김)
    moves = 0          # 확인 창에서 '아니요' 뒤에 옆으로 움직일 칸 수 (+ 오른쪽, - 왼쪽)

    def poll():
        for seq, t, im in grabber.frames_after(state["seq"]):
            state["seq"] = seq
            if in_battle(im):
                state["battle"] = True
            if not state["bag"] and is_bag_open(im):
                state["bag"] = True
                print("  가방 열림 → A 를 천천히")
            state["yn"] = yes_no_cursor(im)
            if state["yn"]:
                if t - state["last_yn"] > 1.0:
                    state["prompts"] += 1      # 확인 창이 새로 뜬 횟수 (2번 이상이면 '아니요'로 한 번 돌아간 것)
                state["last_yn"] = t
            # 창이 열리고 닫히는 프레임은 원 대신 가방이 비쳐 색을 잘못 읽을 수 있어서
            # 확인 창 프레임 3개 연속 같은 포켓몬일 때만 인정
            recent.append(starter_shown(im) if state["yn"] else None)
            del recent[:-3]
            state["mon"] = recent[-1] if len(recent) == 3 and len(set(recent)) == 1 else None
        return state["battle"]

    end = time.monotonic() + STARTER_TIMEOUT
    while time.monotonic() < end:
        if poll():
            if state["prompts"] > 1:
                print(f"  (확인 창이 {state['prompts']}번 떴어요) " + " ".join(trace[-24:]))
            return arm_time
        yn, mon = state["yn"], state["mon"]
        gap = STARTER_BAG_GAP if state["bag"] else STARTER_A_GAP
        hold = False       # True 면 gap 동안 확인 창이 보여도 바로 대응하지 않음 (창이 닫히는 중)
        if yn and mon is None:
            # 확인 창인데 어떤 포켓몬인지 모르겠음 → 아무것도 누르지 않고 다음 화면을 봄
            gap = 0.3
        elif yn and mon != want:
            if yn == "no":
                moves = STARTERS.index(want) - STARTERS.index(mon)
                print(f"  {mon} 이(가) 골라져서 '아니요' 후 {'→' if moves > 0 else '←'} {abs(moves)}칸")
                pad.press(B.A, after=0)
                gap, hold = 1.5, True
            else:
                pad.press(B.DPAD_DOWN, after=0)
                gap = 0.6
        elif yn == "no":
            pad.press(B.DPAD_UP, after=0)        # 원하는 포켓몬 → '예'로
            gap = 0.6
        elif yn is None and moves:
            # '아니요'로 가방에 돌아옴 → 옆으로 옮긴 뒤 A
            for _ in range(abs(moves)):
                pad.press(B.DPAD_RIGHT if moves > 0 else B.DPAD_LEFT, after=0.4)
            moves = 0
            pad.press(B.A, after=0)
        else:
            # 대사 넘기기, 또는 확인 창에서 원하는 포켓몬 + '예'
            pad.press(B.A, after=0, down=0.1 if state["bag"] else STARTER_A_DOWN)
        if state["bag"]:
            trace.append(f"{time.monotonic() - arm_time:.1f}:{yn or '-'}/{(mon or '-')[:2]}")
        state["yn"] = None
        stop = time.monotonic() + gap
        while time.monotonic() < stop:
            check_flags()
            if poll():
                if state["prompts"] > 1:
                    print(f"  (확인 창이 {state['prompts']}번 떴어요) " + " ".join(trace[-24:]))
                return arm_time
            if not hold and state["yn"] is not None and time.monotonic() > stop - gap + 0.3:
                break      # 예/아니요 창이 떴으면 바로 대응
            time.sleep(0.03)
    raise CycleFailed("배틀이 시작되지 않음 (대사/선택 진행 실패)")


def reset_cycle(pad, grabber):
    """리셋하고 인카운터까지 진행. 화면 감시 시작 시각을 돌려줌"""
    t0 = time.monotonic()
    go_home(pad, grabber)
    close_game(pad, grabber)
    t1 = time.monotonic()
    launch_game(pad, grabber)
    t2 = time.monotonic()
    title_to_field(pad, grabber)
    t3 = time.monotonic()

    arm_time = time.monotonic()
    if PROFILE["approach"] in ("step_up", "starter"):
        # 인카운터 1) 위로 한 칸: 화면이 시작 위치에서 바뀔 때까지
        for _ in range(4):
            pad.press(B.DPAD_UP, down=UP_HOLD, after=0)
            if wait_for(grabber, moved_from_field, 1.5):
                break
        else:
            raise CycleFailed("위로 이동이 안 됨")
    # approach == "talk": 바로 앞에서 저장했으므로 이동 없이 A
    if PROFILE["approach"] == "starter":
        # 위로 한 칸 → 라이벌 대사 → 호수 이벤트 → 가방 → 모부기 → "예" 까지 A
        arm = starter_to_battle(pad, grabber)
        print(f"  단계 시간: 게임 종료 {t1 - t0:.1f}s, 실행 {t2 - t1:.1f}s, "
              f"타이틀→입구 {t3 - t2:.1f}s, 입구→배틀 {time.monotonic() - t3:.1f}s")
        return arm

    # 인카운터 2) 배틀이 시작될 때까지 A (시작되면 바로 멈춤)
    flash = FlashWatcher(grabber, arm_time)
    for _ in range(ENCOUNTER_TRIES):
        if flash.seen():
            return arm_time
        pad.press(B.A, after=0)
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            check_flags()
            if flash.seen():
                return arm_time
            time.sleep(0.05)
    return arm_time


def wait_while_paused(state):
    set_state(state)
    print("일시정지 중. 화면에서 '재개'를 누르면 다시 시작해요.")
    while os.path.exists(PAUSE_FILE):
        if os.path.exists(QUIT_FILE):
            raise QuitRequested
        time.sleep(0.2)
    print("재개!")
    set_state("running")


def on_sigterm(*_):
    print("(종료 신호를 받았어요)")
    raise KeyboardInterrupt   # systemctl stop 으로 꺼질 때도 정리 작업 실행


def main():
    signal.signal(signal.SIGTERM, on_sigterm)
    print(f"리셋 대상: {LABEL} ({TARGET}), 기록 위치: {TARGET_DIR}")
    if not PROFILE["ready"] or DEFAULT_BASE is None:
        set_state("stopped")
        raise SystemExit(f"{LABEL}은(는) 아직 준비가 안 됐어요 (녹화로 기준값을 먼저 잡아야 해요). "
                         "bdsp_targets.py 의 ready 를 확인하세요.")
    if HOME_REF is None or FIELD_REF is None:
        set_state("stopped")
        raise SystemExit(f"home_ref.png / {PROFILE['field_ref']} 파일이 "
                         "bdsp_reset.py와 같은 폴더에 있어야 해요.")
    if not os.path.isdir(TARGET_DIR):
        os.makedirs(TARGET_DIR, exist_ok=True)
        os.chmod(TARGET_DIR, 0o777)
    remove(PAUSE_FILE)
    remove(QUIT_FILE)
    set_state("connecting")

    grabber = FrameGrabber()
    grabber.start()
    print("캡처보드 연결됨.")

    try:
        pad = Pad()
    except QuitRequested:
        print("시작 전에 종료 요청을 받았어요.")
        set_state("stopped")
        remove(QUIT_FILE)
        grabber.stop()
        return
    print("연결됨! 3초 후 시작합니다.")
    set_state("running")
    time.sleep(3)

    count = load_count()
    hist = load_history()
    alert = None   # "shiny" 또는 "check"
    retries = 0    # 연속 자동 재시도 횟수
    fails = 0      # 연속으로 리셋이 꼬인 횟수
    pad_fresh = time.monotonic()
    try:
        while True:
            try:
                if os.path.exists(PAUSE_FILE):
                    wait_while_paused(alert or "paused")
                    alert = None
                    retries = 0
                    fails = 0
                    continue

                if PAD_URL and time.monotonic() - pad_fresh > PAD_REFRESH_SEC:
                    pad_fresh = time.monotonic()
                    refresh_pad(pad, grabber)

                # 횟수는 판정까지 간 리셋만 센다 (중간에 꼬이거나 멈추거나 종료하면 그대로)
                n = count + 1
                now = datetime.datetime.now().strftime("%H:%M:%S")
                print(f"[{now}] {n}번째 리셋")

                arm_time = reset_cycle(pad, grabber)
                watch = watch_starter if PROFILE["approach"] == "starter" else watch_encounter
                m, shot, why = watch(grabber, arm_time, DETECT_TIMEOUT)
                base = baseline(hist)

                # 배틀이 아예 시작되지 않은 경우(입력이 씹힘 등)는 이로치와 무관하니
                # 몇 번까지는 멈추지 않고 바로 다시 리셋
                if m is None and why == "no_flash" and retries < AUTO_RETRY_MAX:
                    retries += 1
                    path = save_shot(n, shot, "retry")
                    log_result(n, None, "retry")
                    print(f"  배틀이 시작되지 않아서 다시 리셋해요 "
                          f"({retries}/{AUTO_RETRY_MAX}). 화면 저장: {path}")
                    continue
                if m is not None:
                    retries = 0
                    fails = 0
                    count = n
                    save_count(count)
                    update_field_ref()      # 판정까지 간 회차의 도착 화면만 live 기준으로

                if m is None:
                    path = save_shot(n, shot, "check")
                    save_clip(grabber, path)
                    log_result(n, None, "check")
                    reason = ("배틀 진입이 계속 안 됨" if why == "no_flash"
                              else "배틀 대사를 못 찾음")
                    print(f"  !! 화면 인식 실패 ({reason}). 확인하세요. 화면 저장: {path}")
                    notify("화면 확인 필요",
                           f"{n}번째 리셋에서 화면 인식에 실패해 멈췄어요. ({reason})",
                           "high", "warning", shot)
                    alert = "check"
                    write_file(PAUSE_FILE, "check")
                    continue

                reasons = judge(m, base)
                save_encounter(count, shot, "shiny" if reasons else "normal")
                d2 = "-" if m["delta2"] is None else f"{m['delta2']:.2f}s"
                d1 = "-" if m["delta"] is None else f"{m['delta']:.2f}s"
                info = (f"시간 {d1} (기준 {base['delta']:.2f}) "
                        f"다음대사 {d2} (기준 {base['delta2']:.2f}) "
                        f"{PROFILE['color_names'][0]} {m['blue']:.3f} {PROFILE['color_names'][1]} {m['teal']:.3f}")
                if (reasons and PROFILE["approach"] == "starter"
                        and all(r.startswith("late+") for r in reasons)):
                    # "나타났다!" → "가랏!" 사이가 늘어난 것 = 상대(야생 찌르꼬) 반짝임.
                    # 첫 배틀이라 잡을 수 없으니 멈추지 않고 사진·영상만 남기고 계속
                    path = save_shot(count, shot, "opp_shiny")
                    try:
                        rec_clip = add_shiny_record(f"찌르꼬 (상대, {PROFILE['label']} 리셋 중)", count, path,
                                                    " ".join(reasons))
                    except OSError as e:
                        print(f"  (이로치 기록 저장 실패: {e})")
                        rec_clip = None
                    save_clip(grabber, path, rec_clip)
                    log_result(count, m, "opp_shiny:" + "/".join(reasons))
                    print(f"  상대 포켓몬 이로치 → 이로치 기록에 저장, 멈추지 않고 계속. {info}")
                    notify("상대 찌르꼬 이로치 (계속 진행)",
                           f"{count}번째 리셋. 이로치 기록에 저장하고 멈추지 않았어요.\n{info}",
                           "default", "bird", shot)
                    wait(AFTER_NORMAL)
                    continue
                if reasons:
                    path = save_shot(count, shot, "shiny")
                    save_clip(grabber, path)
                    log_result(count, m, "shiny:" + "/".join(reasons))
                    print(f"  ★★★ 이로치 의심! {info} {reasons}")
                    print(f"  화면 저장: {path}")
                    notify("★ 이로치 의심! ★",
                           f"{count}번째 리셋에서 멈췄어요. 웹/앱에서 장면 영상을 확인하세요.\n"
                           f"{info}", "urgent", "sparkles", shot)
                    alert = "shiny"
                    write_file(PAUSE_FILE, "shiny")
                    continue

                log_result(count, m, "normal")
                print(f"  일반 개체. {info}")
                hist.append(m)
                save_history(hist)
                wait(AFTER_NORMAL)

            except CycleFailed as e:
                fails += 1          # 꼬여서 다시 하는 리셋은 횟수에 안 들어감
                print(f"  리셋이 꼬였어요: {e}. 처음부터 다시 할게요 ({fails}번째)")
                if fails >= FAIL_PAUSE_AFTER:
                    path = save_shot(count, grabber.frames_after(0)[-1][2]
                                     if grabber.frames_after(0) else None, "stuck")
                    notify("리셋이 계속 꼬여요",
                           f"{fails}번 연속으로 진행이 안 됐어요: {e}", "high",
                           "warning")
                    print(f"  !! {fails}번 연속 실패. 멈출게요. 화면 저장: {path}")
                    alert = "check"
                    fails = 0
                    write_file(PAUSE_FILE, "check")
            except Reconnected:
                pass                # 끊겨서 다시 하는 리셋은 횟수에 안 들어감
            except PauseRequested:
                if alert is None:
                    print("\n중단 요청을 받았어요. 게임 화면은 그대로 두세요!")
    except QuitRequested:
        print(f"\n종료. 총 {count}번 리셋했어요.")
        print("스위치를 '잡는 방법/순서 변경' 화면으로 옮겨서 컨트롤러 연결을 끊을게요.")
        try:
            remove(QUIT_FILE)
            remove(PAUSE_FILE)
            set_state("running")
            park_at_grip(pad, grabber)
            print("  잡는 방법/순서 변경 화면 도착. 컨트롤러 연결이 끊겼어요.")
        except Exception as e:     # 버튼이 안 먹거나 화면이 다르면 그냥 끝냄
            print(f"  이동하지 못했어요 ({e}). 그대로 종료해요.")
    except KeyboardInterrupt:
        print(f"\n종료. 총 {count}번 리셋했어요.")
    except Exception as e:
        notify("매크로가 오류로 멈췄어요", f"{count}번째 리셋 중 오류: {e}"[:300],
               "high", "x")
        time.sleep(3)   # 알림이 전송될 시간
        raise
    finally:
        set_state("stopped")
        remove(QUIT_FILE)
        grabber.stop()


if __name__ == "__main__":
    main()
