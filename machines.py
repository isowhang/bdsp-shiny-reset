"""여러 게임기(스위치 여러 대 + DS 등)를 한 서버에서 돌리기 위한 기기 목록과 기기별 파일 경로.

기기 목록: ~/bdsp_machines.json
  [
    {"id": "main",    "label": "스위치 1", "platform": "switch",
     "device": "/dev/video0", "pad_url": "http://<파이 주소>:8090", "audio": "hw:CARD=MS2109"},
    {"id": "switch2", "label": "스위치 2", "platform": "switch",
     "device": "/dev/video2", "pad_url": "http://<두번째 Pi>:8090", "audio": "hw:CARD=MS2109_1"},
    {"id": "ds1",     "label": "DS",       "platform": "ds"}
  ]
- 파일이 없으면 지금처럼 스위치 1대("main")만 있는 것으로 본다.
- "main" 은 예전 파일 이름(~/bdsp_state, ~/bdsp_stop, /dev/shm/bdsp_preview.* …)과
  예전 서비스 이름(bdsp-macro)을 그대로 쓴다 → 지금 돌고 있는 매크로는 바뀌는 게 없음.
- 다른 기기는 파일 이름에 기기 id 가 붙고(~/bdsp_switch2_state …), 기록은 ~/bdsp_m_<id>/ 아래에 따로 쌓이며,
  서비스는 bdsp-macro@<id> (systemd 템플릿, setup_machine.sh 로 설치).
- 매크로는 환경변수 BDSP_MACHINE 으로 자기 기기 id 를 안다 (없으면 main).
"""
import json
import os

MAIN = "main"
FILE_NAME = "bdsp_machines.json"


def _default(home):
    return {"id": MAIN, "label": "스위치", "platform": "switch",
            "device": os.environ.get("BDSP_VIDEO_DEVICE") or None,   # None: 꽂힌 캡처보드 자동 탐색
            "pad_url": os.environ.get("BDSP_PAD_URL") or None,
            "audio": os.environ.get("BDSP_AUDIO_DEVICE", "hw:CARD=MS2109")}


def load(home):
    """기기 목록 (항상 main 이 맨 앞). 파일이 깨졌거나 없으면 main 하나"""
    items = []
    try:
        with open(os.path.join(home, FILE_NAME)) as f:
            items = [m for m in json.load(f) if isinstance(m, dict) and m.get("id")]
    except (FileNotFoundError, PermissionError, ValueError):
        pass
    main = _default(home)
    out, seen = [], set()
    for m in items:
        mid = str(m["id"])
        if not mid.replace("_", "").replace("-", "").isalnum() or mid in seen:
            continue      # 파일 이름·서비스 이름에 쓰이므로 영문/숫자/-/_ 만
        seen.add(mid)
        base = dict(main) if mid == MAIN else {"platform": "switch", "pad_url": None,
                                                 "device": None, "audio": None}
        base.update({k: v for k, v in m.items() if v is not None})
        base["id"] = mid
        base.setdefault("label", mid)
        out.append(base)
    if MAIN not in seen:
        out.insert(0, main)
    else:
        out.sort(key=lambda m: m["id"] != MAIN)
    return out


def get(home, mid=None):
    """기기 하나. 모르는 id 면 None"""
    mid = mid or MAIN
    for m in load(home):
        if m["id"] == mid:
            return m
    return None


def current_id():
    """매크로 프로세스가 맡은 기기 id"""
    return os.environ.get("BDSP_MACHINE") or MAIN


def files(home, mid=None):
    """기기별 제어·상태 파일 경로"""
    mid = mid or MAIN
    if mid == MAIN:
        p, shm = f"{home}/bdsp", "/dev/shm/bdsp"
    else:
        p, shm = f"{home}/bdsp_{mid}", f"/dev/shm/bdsp_{mid}"
    return {
        "pause": f"{p}_stop",            # 있으면 일시정지
        "quit": f"{p}_quit",             # 있으면 종료
        "state": f"{p}_state",           # 매크로 상태
        "target": f"{p}_target",         # 리셋 대상 이름
        "recapture": f"{p}_recapture",   # 있으면 매크로가 캡처보드를 다시 찾아 엶 (웹 버튼)
        "capture_choice": f"{p}_capture_device",   # 웹에서 고른 캡처 장치 (없으면 자동)
        "preview_png": f"{shm}_preview.png",
        "preview_jpg": f"{shm}_preview.jpg",
        "data_home": home if mid == MAIN else f"{home}/bdsp_m_{mid}",   # 대상별 기록 폴더의 부모
    }


# 영상 캡처 장치로 보지 않을 이름 (노트북 내장 카메라 등)
_NOT_CAPTURE = ("webcam", "integrated", "camera", "facetime")


def find_captures():
    """꽂혀 있는 영상 캡처 장치 [(번호, 이름)] (/sys/class/video4linux 에서 영상 스트림(index 0)만).
    USB 포트를 옮겨 꽂으면 /dev/videoN 번호가 바뀌어서 이름으로 찾음"""
    out = []
    base = "/sys/class/video4linux"
    try:
        names = sorted(os.listdir(base), key=lambda n: int(n[5:]) if n[5:].isdigit() else 999)
    except OSError:
        return out
    for n in names:
        if not n.startswith("video") or not n[5:].isdigit():
            continue
        try:
            with open(f"{base}/{n}/name") as f:
                name = f.read().strip()
            with open(f"{base}/{n}/index") as f:
                index = f.read().strip()
        except OSError:
            continue
        if index != "0" or any(w in name.lower() for w in _NOT_CAPTURE):
            continue
        out.append((int(n[5:]), name))
    return out


def _links(folder):
    """/dev/v4l/by-id 등: {videoN 번호: 링크 경로}"""
    out = {}
    try:
        for n in sorted(os.listdir(folder)):
            real = os.path.realpath(os.path.join(folder, n))
            num = os.path.basename(real).removeprefix("video")
            if num.isdigit() and n.endswith("index0"):
                out.setdefault(int(num), os.path.join(folder, n))
    except OSError:
        pass
    return out


def list_videos():
    """웹에서 고를 수 있는 영상 장치 전부 (내장 카메라 포함, 영상 스트림 index 0 만).
    [{"num", "name", "id"(고유 이름 경로: 포트를 옮겨도 같음), "port", "capture"(자동 탐색 대상인지)}]"""
    by_id, by_path = _links("/dev/v4l/by-id"), _links("/dev/v4l/by-path")
    out = []
    base = "/sys/class/video4linux"
    try:
        names = sorted(os.listdir(base), key=lambda n: int(n[5:]) if n[5:].isdigit() else 999)
    except OSError:
        return out
    for n in names:
        if not n.startswith("video") or not n[5:].isdigit():
            continue
        try:
            with open(f"{base}/{n}/name") as f:
                name = f.read().strip()
            with open(f"{base}/{n}/index") as f:
                index = f.read().strip()
        except OSError:
            continue
        if index != "0":
            continue
        num = int(n[5:])
        port = by_path.get(num, "")
        # by-path 예: pci-0000:00:1d.0-usb-0:1.1:1.0-video-index0 → USB 포트 "1.1"
        parts = port.split("-usb-")[-1].split(":") if "-usb-" in port else []
        port = parts[1] if len(parts) > 1 else ""
        out.append({"num": num, "name": name, "id": by_id.get(num) or f"/dev/video{num}",
                    "port": port, "capture": not any(w in name.lower() for w in _NOT_CAPTURE)})
    return out


def chosen_device(home, mid=None):
    """웹에서 고른 캡처 장치 (없으면 None = 자동)"""
    try:
        with open(files(home, mid)["capture_choice"]) as f:
            return f.read().strip() or None
    except OSError:
        return None


def resolve_device(device):
    """기기 목록의 device 값 → cv2 로 열 값. 없으면(None) 자동 탐색(첫 캡처 장치, 없으면 0).
    "/dev/videoN" 은 번호로, by-path 같은 경로는 그대로"""
    if device is None or device == "" or device == "auto":
        found = find_captures()
        return found[0][0] if found else 0
    if isinstance(device, str) and device.removeprefix("/dev/video").isdigit():
        return int(device.removeprefix("/dev/video"))
    if isinstance(device, str) and os.path.islink(device):
        real = os.path.realpath(device)
        if real.removeprefix("/dev/video").isdigit():
            return int(real.removeprefix("/dev/video"))
    return device


def service(mid=None):
    mid = mid or MAIN
    return "bdsp-macro" if mid == MAIN else f"bdsp-macro@{mid}"
