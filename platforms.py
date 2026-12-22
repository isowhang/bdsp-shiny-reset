"""게임기(플랫폼) 구분

매크로 대상마다 어떤 게임기에서 돌아가는지(platform)를 적어 두고,
여기서 그 게임기에 맞는 화면 캡처 방식·버튼 입력 방식·화면 배치를 고른다.

  switch : 스위치 2. HDMI 캡처보드(/dev/video0, UVC) + Pi 블루투스 가상 프로콘
  3ds    : 3DS. Loopy 3DS 캡처보드(구형 3DS 또는 N3DSXL, capture_3ds.py)
  ds     : DS. Loopy DS 캡처보드 달린 DS, 또는 3DS 보드 달린 3DS에서 실행
  gba    : GBA 게임. DS(GBA 슬롯) 또는 3DS에서 실행

휴대용 기기 버튼은 하드웨어로 누른다 (handheld_pad.open_controller):
  - USB 무선 송신기(insideGadgets USB TX, usb_tx.py) → 게임기 안 무선 수신 보드
  - GPIO 배선 장치(handheld_pad_server.py) → 버튼 접점에 직접 연결
플랫폼마다 ~/pad_<플랫폼>.json 에 어느 쪽인지 적는다.

이 파일은 파이썬 기본 기능만 쓴다 (웹 모니터가 venv 밖 python3 로 import).
"""

DEFAULT_PLATFORM = "switch"

# 3DS 화면 크기 (캡처보드가 주는 원본 해상도)
TOP_W, TOP_H = 400, 240
BOT_W, BOT_H = 320, 240

PLATFORMS = {
    "switch": {
        "label": "스위치",
        "capture": "uvc",            # bdsp_reset.FrameGrabber (OpenCV V4L2)
        "controller": "switch_bt",   # bdsp_pad.NxbtController / RemoteController
        "crops": {},                 # 한 장 (640x360 으로 줄여서 씀)
    },
    # 휴대용: 캡처는 Loopy 보드(capture_3ds.open_capture: N3DSXL·구형 3DS·DS 보드 자동 인식)
    # crops: 캡처보드 종류("3ds" = 3DS 보드 400x240/320x240, "ds" = DS 보드 256x192 두 장)별로
    #        각 화면에서 잘라 낼 [x0, y0, x1, y1]. None 이면 화면 전체
    "3ds": {
        "label": "3DS",
        "capture": "loopy",
        "controller": "handheld_hw",
        "crops": {"3ds": {"top": None, "bottom": None}},
    },
    "ds": {
        "label": "DS",
        "capture": "loopy",
        "controller": "handheld_hw",
        "crops": {
            "ds": {"top": None, "bottom": None},
            # 3DS에서 START/SELECT 누른 채 실행한 1:1 화면 기준 (256x192 가 가운데)
            "3ds": {"top": (72, 24, 328, 216), "bottom": (32, 24, 288, 216)},
        },
    },
    "gba": {
        "label": "GBA",
        "capture": "loopy",
        "controller": "handheld_hw",
        "crops": {
            # DS(초판/Lite)의 GBA 슬롯 실행: 240x160 이 위 화면 가운데 (설정에 따라 아래 화면일 수 있음)
            "ds": {"top": (8, 16, 248, 176)},
            # 3DS 1:1 실행 기준
            "3ds": {"top": (80, 40, 320, 200)},
        },
    },
}


def get(name):
    """플랫폼 설정. 모르는 이름이면 KeyError"""
    return PLATFORMS[name]


def of_target(profile):
    """대상 설정(dict)의 플랫폼 이름. 적혀 있지 않으면 스위치 (예전 대상들)"""
    return (profile or {}).get("platform", DEFAULT_PLATFORM)


def label(name):
    p = PLATFORMS.get(name)
    return p["label"] if p else name


def source_kind(im):
    """캡처 화면 크기로 보드 종류 판단: 높이 240 이면 3DS 보드, 192 면 DS 보드"""
    return "3ds" if im.shape[0] == 240 else "ds"


def screens(platform, kind):
    """그 플랫폼이 그 보드에서 쓰는 화면 이름들 (예: ["top", "bottom"])"""
    return list(PLATFORMS[platform]["crops"].get(kind, {}))


def crop(frames, platform, screen):
    """캡처 결과에서 그 플랫폼의 화면 하나를 잘라 낸다.

    frames: 휴대용이면 {"top": ndarray, "bottom": ndarray}, 스위치면 ndarray 한 장
    screen: "top" / "bottom"
    """
    p = PLATFORMS[platform]
    if p["capture"] != "loopy":
        return frames
    im = frames[screen]
    kind = source_kind(im)
    box = p["crops"][kind][screen]
    if box is None:
        return im
    x0, y0, x1, y1 = box
    return im[y0:y1, x0:x1]
