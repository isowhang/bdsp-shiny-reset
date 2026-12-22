#!/usr/bin/env python3
"""BDSP 리셋 원격 모니터 (휴대폰 브라우저용)

휴대폰에서  http://<Pi 주소>:8080  으로 접속하면
실시간 캡처 화면, 리셋 횟수, 판별 결과를 보고 중단/재개/종료를 할 수 있다.
추가 설치 없이 파이썬 기본 기능만 사용한다.
"""
import os
import glob
import json
import time
import subprocess
import urllib.parse
import threading
import shutil
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

import bdsp_targets
import frlg_web
import importlib
import machines

try:
    import platforms
except ImportError:      # platforms.py 를 아직 배포하지 않은 서버
    platforms = None


# ---------------------------------------------------------------- 이로치 도트 (대상 포켓몬)
# PokeAPI 스프라이트 저장소의 이로치 앞모습 도트. 처음 한 번 받아서 서버에 보관
#   1~493: 4세대(DP), 494~649: 5세대(BW), 그 뒤: 기본 이로치 그림
_SPRITE_BASE = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/"


def sprite_urls(dex, anim):
    """받아 볼 주소 순서. anim=True: 움직이는 GIF (블랙·화이트 도트 → 쇼다운 도트)"""
    if anim:
        return [_SPRITE_BASE + f"versions/generation-v/black-white/animated/shiny/{dex}.gif",
                _SPRITE_BASE + f"other/showdown/shiny/{dex}.gif"]
    if dex <= 493:
        return [_SPRITE_BASE + f"versions/generation-iv/diamond-pearl/shiny/{dex}.png"]
    if dex <= 649:
        return [_SPRITE_BASE + f"versions/generation-v/black-white/shiny/{dex}.png"]
    return [_SPRITE_BASE + f"shiny/{dex}.png"]
SPRITE_DIR = os.path.expanduser("~/bdsp_sprites")


def sprite_file(dex, anim=False):
    """도감 번호의 이로치 도트 파일 (없으면 받아 옴). 움직이는 GIF 가 없으면 정지 PNG. 실패하면 None"""
    if not str(dex).isdigit() or not 1 <= int(dex) <= 1025:
        return None
    dex = int(dex)
    ext, magic = ("gif", b"GIF8") if anim else ("png", b"\x89PNG")
    path = os.path.join(SPRITE_DIR, f"{dex}.{ext}")
    if os.path.exists(path):
        return path
    if anim and os.path.exists(path + ".none"):          # 예전에 없던 것: 정지 그림으로
        return sprite_file(dex)
    for url in sprite_urls(dex, anim):
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                data = r.read()
        except OSError:
            continue
        if data.startswith(magic):
            os.makedirs(SPRITE_DIR, exist_ok=True)
            with open(path + ".tmp", "wb") as f:
                f.write(data)
            os.replace(path + ".tmp", path)
            return path
    if anim:
        try:
            os.makedirs(SPRITE_DIR, exist_ok=True)
            open(path + ".none", "w").close()
        except OSError:
            pass
        return sprite_file(dex)
    return None


def platform_fits(prof, machine):
    """그 기기에서 돌릴 수 있는 대상인지 (스위치 기기 → 스위치 대상, DS 기기 → DS/GBA 대상 등)"""
    mp = machine.get("platform", "switch")
    tp = prof.get("platform", "switch")
    if mp == tp:
        return True
    # DS 기기는 GBA 슬롯 게임, 3DS 기기는 DS/GBA 게임도 돌릴 수 있음
    return (mp, tp) in (("ds", "gba"), ("3ds", "ds"), ("3ds", "gba"))


def platform_info(prof):
    """대상의 게임기 이름과 표시 이름. 표시 이름은 게임 이름이 있으면 그것 (예: "switch", "브다샤펄")"""
    name = prof.get("platform", "switch")
    return name, prof.get("game") or (platforms.label(name) if platforms else name)

_targets_mtime = [os.path.getmtime(bdsp_targets.__file__)]


def reload_targets():
    """bdsp_targets.py 가 바뀌면 다시 읽음 (대상 설정을 고쳐도 웹을 재시작할 필요 없게)"""
    try:
        m = os.path.getmtime(bdsp_targets.__file__)
        if m != _targets_mtime[0]:
            _targets_mtime[0] = m
            importlib.reload(bdsp_targets)
    except (OSError, SyntaxError, ImportError):
        pass
import bdsp_pad
import urllib.request

try:
    import sysinfo       # 기기 상태 (온도·CPU·메모리)
except ImportError:
    sysinfo = None

PORT = int(os.environ.get("BDSP_WEB_PORT") or 8080)

# ---------------------------------------------------------------- 기기 (스위치 여러 대 + DS 등)
# 요청마다 ?m=<기기 id> 로 어느 기기를 보는지 정한다 (없으면 main = 예전 스위치 1대).
# 요청은 스레드마다 따로 처리되므로 thread-local 에 둔다.
_ctx = threading.local()


def MID():
    return getattr(_ctx, "mid", machines.MAIN)


def MACHINE():
    return machines.get(HOME, MID()) or machines.get(HOME)


def MF():
    return machines.files(HOME, MID())


def SERVICE():
    return machines.service(MID())


def machine_pad_url():
    return MACHINE().get("pad_url")

HOME = os.path.expanduser("~")
STREAM_MAX_FPS = 20

# 게임 소리: 캡처보드(MS2109)의 USB 오디오(48kHz 스테레오). 듣는 사람이 있을 때만 ffmpeg 로 녹음.
# 지연을 줄이려고 압축 없는 PCM(24kHz 스테레오 16비트, 초당 96KB)을 보내고
# 브라우저가 Web Audio 로 바로 재생한다. (MP3 는 브라우저가 몇 초씩 모아서 재생해 늦음)
AUDIO_RATE = 24000


def audio_cmd(device):
    return ["ffmpeg", "-hide_banner", "-loglevel", "error",
            "-fflags", "nobuffer", "-flags", "low_delay",
            "-f", "alsa", "-ac", "2", "-ar", "48000", "-i", device,
            "-ar", str(AUDIO_RATE), "-ac", "2", "-f", "s16le",
            "-flush_packets", "1", "-"]


class AudioHub:
    """캡처보드 소리를 한 번만 열고 여러 청취자에게 나눠 줌"""

    def __init__(self, device):
        self.device = device
        self.lock = threading.Lock()
        self.listeners = []
        self.procs = None

    def _start(self):
        enc = subprocess.Popen(audio_cmd(self.device), stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL)
        self.procs = (enc,)
        threading.Thread(target=self._pump, args=(enc,), daemon=True).start()

    def _stop(self):
        if self.procs:
            for p in self.procs:
                p.kill()
            self.procs = None

    def _pump(self, enc):
        while True:
            chunk = enc.stdout.read1(2048)
            if not chunk:
                break
            with self.lock:
                for q in self.listeners:
                    q.append(chunk)
                    if len(q) > 50:       # 느린 청취자는 오래된 소리를 버림 (약 1초)
                        del q[:40]
        with self.lock:
            if self.procs and self.procs[0] is enc:
                self.procs = None

    def subscribe(self):
        q = []
        with self.lock:
            if self.procs is None:
                try:
                    self._start()
                except OSError:
                    return None       # ffmpeg 없음 (setup_audio.sh 필요)
            self.listeners.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.listeners:
                self.listeners.remove(q)
            if not self.listeners:
                self._stop()

    def alive(self):
        with self.lock:
            return self.procs is not None


_audio_hubs = {}
_audio_lock = threading.Lock()


def audio_hub():
    """지금 요청한 기기의 캡처보드 소리 (기기마다 하나)"""
    m = MACHINE()
    dev = m.get("audio")
    if not dev:
        return None
    with _audio_lock:
        hub = _audio_hubs.get(m["id"])
        if hub is None or hub.device != dev:
            hub = _audio_hubs[m["id"]] = AudioHub(dev)
        return hub

# ---------------------------------------------------------------- Ten Lines (시드 계산 페이지)
# 노트북의 "포켓몬 시드 선별 정렬/ten-lines-sorted" 를 vite build 한 결과를 ~/bdsp/tenlines 에 두고 그대로 보여 줌
TENLINES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tenlines")
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".wasm": "application/wasm",
                ".json": "application/json", ".png": "image/png", ".ico": "image/x-icon",
                ".svg": "image/svg+xml", ".bin": "application/octet-stream",
                ".woff2": "font/woff2", ".woff": "font/woff"}


def tenlines_file(url_path):
    """/tenlines/... 를 실제 파일 경로로 (폴더 밖은 거부)"""
    rel = urllib.parse.unquote(url_path[len("/tenlines/"):]) or "index.html"
    full = os.path.realpath(os.path.join(TENLINES_DIR, rel))
    if not full.startswith(os.path.realpath(TENLINES_DIR) + os.sep) or not os.path.isfile(full):
        return None
    return full


# ---------------------------------------------------------------- 컨트롤러 (Pi pad_server)
PAD_TOKEN_FILE = f"{HOME}/bdsp_pad_token.txt"
_pad_states = {}     # 기기 id → Pi 컨트롤러 상태


def pad_client(url=None):
    url = url or machine_pad_url()
    if not url:
        return None
    return bdsp_pad.RemoteController(url, bdsp_pad.read_token(PAD_TOKEN_FILE) or "",
                                     timeout=2.0)


def pad_state():
    if not machine_pad_url():
        return "none"
    return _pad_states.get(MID(), "unknown")


def pad_poller():
    """기기마다 Pi 컨트롤러 상태를 2초마다 읽어 둠 (페이지마다 Pi 에 묻지 않도록)"""
    while True:
        for m in machines.load(HOME):
            if m.get("pad_url") and m.get("platform", "switch") == "switch":
                _pad_states[m["id"]] = pad_client(m["pad_url"]).state()
        time.sleep(2)


# 매크로가 직접 버튼을 누르는 중에는 손으로 누르면 꼬이므로 막는다
MANUAL_BLOCKED = ("running", "reconnecting")
AUDIO_READY = shutil.which("ffmpeg") is not None


def target_paths():
    """지금 고른 대상의 기록 파일 경로 (횟수/로그/멈춘 화면은 대상별로 따로)"""
    return bdsp_targets.paths(bdsp_targets.current_target(HOME, MF()["target"]), MF()["data_home"])

SHINY_ODDS = 1 / 4096
# 홈서버 모드: 블루투스는 Pi 의 pad_server.py 가 맡으므로 재시작도 그쪽에 요청
PAD_URL = os.environ.get("BDSP_PAD_URL")


# ---------------------------------------------------------------- 상태 읽기
def read_text(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except FileNotFoundError:
        return default


def read_count():
    try:
        return int(read_text(target_paths()["count"], "0"))
    except ValueError:
        return 0


def last_log_row():
    try:
        with open(target_paths()["log"], "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 300))
            lines = f.read().decode(errors="ignore").strip().splitlines()
        if not lines or lines[-1].startswith("count"):
            return None
        return lines[-1].split(",")
    except FileNotFoundError:
        return None


def reset_speed():
    """최근 리셋 속도. 기록 파일의 마지막 20회(최근 30분 안) 시각으로 계산.
    반환: {"per_hour", "avg_sec", "last_hour"} 또는 None"""
    import datetime
    try:
        with open(target_paths()["log"], "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 8000))
            lines = f.read().decode(errors="ignore").strip().splitlines()
    except FileNotFoundError:
        return None
    times = []
    for line in lines[-120:]:
        cols = line.split(",")
        if len(cols) < 2:
            continue
        try:
            times.append(datetime.datetime.strptime(cols[1], "%Y-%m-%d %H:%M:%S").timestamp())
        except ValueError:
            continue
    if not times:
        return None
    now = time.time()
    last_hour = sum(1 for t in times if now - t <= 3600)
    recent = [t for t in times[-20:] if times[-1] - t <= 1800]
    if len(recent) < 2 or now - times[-1] > 900:
        return {"per_hour": None, "avg_sec": None, "last_hour": last_hour}
    avg = (recent[-1] - recent[0]) / (len(recent) - 1)
    return {"per_hour": round(3600 / avg, 1), "avg_sec": round(avg), "last_hour": last_hour}


_total_cache = {}
TOTAL_GAP_MAX = 600      # 기록 사이가 이보다 길면 매크로가 꺼져 있던 것으로 보고 빼기


def total_time(count):
    """이 대상에 매크로가 실제로 돈 총 시간(초). 기록 파일의 이웃한 리셋 시각 차이를 더함
    (10분 넘게 벌어진 곳은 꺼져 있던 시간이라 뺌). 기록이 없는 예전 회차(디아루가 초반 등)는
    중간 리셋 간격으로 채움. 반환: {"sec", "estimated"} 또는 None"""
    import datetime
    path = target_paths()["log"]
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_mtime, st.st_size)
    c = _total_cache.get(path)
    if not c or c[0] != key:
        times = []
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                cols = line.split(",")
                if len(cols) < 2:
                    continue
                try:
                    times.append(datetime.datetime.strptime(cols[1], "%Y-%m-%d %H:%M:%S").timestamp())
                except ValueError:
                    continue
        gaps = [b - a for a, b in zip(times, times[1:]) if 0 < b - a <= TOTAL_GAP_MAX]
        med = sorted(gaps)[len(gaps) // 2] if gaps else 0
        c = (key, sum(gaps), len(times), med)
        _total_cache[path] = c
    _, sec, rows, med = c
    missing = max(0, count - rows)
    return {"sec": round(sec + missing * med), "estimated": missing > max(20, count // 50)}  # 조금 빠진 건 무시


RECORDS_FILE = f"{HOME}/bdsp_shiny_records.json"
RECORDS_DIR = f"{HOME}/bdsp_shiny_records"


def load_records():
    try:
        with open(RECORDS_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return []


def save_shiny_record():
    """지금 대상·횟수·멈춘 화면을 이로치 기록에 추가. (ok, 메시지)"""
    import datetime
    st = get_status()
    if st["state"] not in ("shiny", "check"):
        return False, "이로치 의심으로 멈춘 상태가 아니에요"
    recs = load_records()
    if any(r["target"] == st["target"] and r["count"] == st["count"] for r in recs):
        return False, "이미 저장했어요"
    now = datetime.datetime.now()
    img = None
    shot = latest_shot()
    if shot:
        os.makedirs(RECORDS_DIR, exist_ok=True)
        img = f"{now:%Y%m%d_%H%M%S}_{st['target']}_{st['count']}.jpg"
        shutil.copyfile(shot, os.path.join(RECORDS_DIR, img))
    clip = None
    if shot_clip(shot):
        clip = img[:-4] + ".mp4"
        shutil.copyfile(shot_clip(shot), os.path.join(RECORDS_DIR, clip))
    recs.append({"target": st["target"], "machine": MID(), "label": st["label"], "count": st["count"],
                 "time": now.strftime("%Y-%m-%d %H:%M"), "img": img, "clip": clip})
    tmp = RECORDS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(recs, f, ensure_ascii=False, indent=1)
    os.replace(tmp, RECORDS_FILE)
    return True, f"{st['label']} {st['count']}번째 리셋을 저장했어요"


def shot_clip(shot):
    """사진과 같은 이름의 장면 영상 (.mp4), 없으면 None"""
    if not shot:
        return None
    clip = os.path.splitext(shot)[0] + ".mp4"
    return clip if os.path.exists(clip) else None


def latest_shot():
    files = sorted(glob.glob(f"{target_paths()['shots']}/*.jpg"))
    return files[-1] if files else None


def service_active():
    try:
        r = subprocess.run(["systemctl", "is-active", SERVICE()],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() in ("active", "activating")
    except (OSError, subprocess.TimeoutExpired):
        return False


def sudo_systemctl(*args):
    try:
        subprocess.run(["sudo", "-n", "systemctl", *args],
                       capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        pass


def service_log(lines=40):
    try:
        r = subprocess.run(["sudo", "-n", "journalctl", "-u", SERVICE(), "-n",
                            str(lines), "--no-pager", "-o", "cat"],
                           capture_output=True, text=True, timeout=10)
        return r.stdout or r.stderr or "(로그 없음)"
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"(로그를 읽을 수 없어요: {e})"


def get_status():
    count = read_count()
    state = read_text(MF()["state"], "stopped")
    if not service_active():
        state = "stopped"
    if os.path.exists(MF()["pause"]) and state == "running":
        state = "paused"

    detect = None
    row = last_log_row()
    if row and len(row) >= 6:
        detect = {
            "count": row[0], "time": row[1], "delta": row[2],
            "blue": row[3], "teal": row[4], "result": row[5],
            "delta2": row[6] if len(row) >= 7 else "",
        }

    try:
        preview_age = time.time() - os.path.getmtime(MF()["preview_png"])
    except FileNotFoundError:
        preview_age = None

    shot = latest_shot()
    reload_targets()
    target = bdsp_targets.current_target(HOME, MF()["target"])
    prof = bdsp_targets.TARGETS[target]
    plat, plat_label = platform_info(prof)
    return {
        "target": target,
        "label": prof["label"],
        "platform": plat,               # switch / 3ds / ds / gba
        "platform_label": plat_label,
        "color_names": prof["color_names"],
        "dex": prof.get("dex"),         # 이로치 도트: /sprite/<dex>.png
        "targets": [{"name": k, "label": v["label"], "ready": v["ready"], "dex": v.get("dex"),
                     "platform": platform_info(v)[0], "platform_label": platform_info(v)[1]}
                    for k, v in bdsp_targets.TARGETS.items()
                    if platform_fits(v, MACHINE())],
        # 이 서버가 맡은 게임기들 (스위치 여러 대 + DS 등). 웹/앱의 기기 탭
        "machine": MID(),
        "machine_label": MACHINE()["label"],
        "machine_platform": MACHINE().get("platform", "switch"),
        "machines": [{"id": m["id"], "label": m["label"], "platform": m.get("platform", "switch"),
                      "platform_label": platforms.label(m.get("platform", "switch"))
                      if platforms else m.get("platform", "switch")}
                     for m in machines.load(HOME)],
        "count": count,
        "state": state,
        "chance": (1 - (1 - SHINY_ODDS) ** count) * 100,
        "speed": reset_speed(),
        "total": total_time(count),     # 이 대상 매크로 총 소요 시간
        "detect": detect,
        "preview_live": preview_age is not None and preview_age < 3,
        "audio_ready": AUDIO_READY,
        "pad": pad_state(),
        "shot": os.path.basename(shot) if shot else None,
        "clip": os.path.basename(shot_clip(shot)) if shot_clip(shot) else None,
    }


# ---------------------------------------------------------------- 기기 상태 (🌡️ 기기 탭)
# 홈서버 자신은 sysinfo.collect(), 다른 기기는 그 기기에서 돌고 있는 sysinfo.py(포트 8092)에 묻는다.
# 기기 목록: ~/bdsp_devices.json = [{"name": "라즈베리파이", "role": "...", "url": "http://.../sysinfo"}]
# 파일이 없으면 Pi 컨트롤러 주소(BDSP_PAD_URL)의 호스트로 자동.
DEVICES_FILE = f"{HOME}/bdsp_devices.json"
HUMIDIFIER_URL = os.environ.get("HUMIDIFIER_URL", "http://127.0.0.1:8081/humidifier")
_system_cache = {"t": 0, "v": None}
_system_lock = threading.Lock()


def device_list():
    try:
        with open(DEVICES_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        pass
    if PAD_URL:
        host = urllib.parse.urlsplit(PAD_URL).hostname
        return [{"name": "라즈베리파이", "role": "스위치 컨트롤러 (블루투스)",
                 "url": f"http://{host}:8092/sysinfo"}]
    return []


def fetch_json(url, timeout=2.5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def system_status():
    with _system_lock:
        if _system_cache["v"] and time.time() - _system_cache["t"] < 3:
            return _system_cache["v"]
    devices = []
    me = {"name": "홈서버", "role": "화면 인식·웹·가습기 제어"}
    if sysinfo:
        me.update(sysinfo.collect_cached())
    else:
        me.update(ok=False, error="sysinfo.py 가 서버에 없어요")
    devices.append(me)
    for d in device_list():
        info = {"name": d.get("name", "기기"), "role": d.get("role", "")}
        try:
            info.update(fetch_json(d["url"]))
        except Exception as e:
            info.update(ok=False, error=f"응답 없음 ({type(e).__name__}) · 그 기기에서 sysinfo.py 가 돌고 있나요?")
        devices.append(info)
    room = None
    try:
        h = fetch_json(HUMIDIFIER_URL, timeout=4)
        if h.get("ok"):
            room = {k: h.get(k) for k in ("temperature", "humidity", "power", "status",
                                         "target_humidity", "water_level")}
    except Exception:
        pass
    v = {"devices": devices, "room": room, "time": int(time.time())}
    with _system_lock:
        _system_cache.update(t=time.time(), v=v)
    return v


DEVICES_PAGE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>기기 상태</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, -apple-system, "Apple SD Gothic Neo",
         "Noto Sans KR", sans-serif; background: #000; color: #eee; }
  .wrap { max-width: 640px; margin: 0 auto; padding: 12px; }
  .nav { display: flex; gap: 8px; margin-bottom: 12px; }
  .nav a { flex: 1; text-align: center; padding: 10px 0; border-radius: 10px;
           background: #1b1b1b; color: #aaa; text-decoration: none; font-weight: 700; }
  .nav a.on { background: #2a3a55; color: #fff; }
  .card { background: #141414; border-radius: 12px; padding: 14px; margin-bottom: 12px; }
  .head { display: flex; justify-content: space-between; align-items: baseline; }
  .head b { font-size: 19px; }
  .sub { color: #888; font-size: 13px; }
  .big { display: flex; justify-content: space-around; text-align: center; margin: 12px 0 6px; }
  .big b { display: block; font-size: 32px; }
  .big span { color: #999; font-size: 13px; }
  .bar { height: 8px; background: #2a2a2a; border-radius: 4px; overflow: hidden; margin: 3px 0 9px; }
  .bar i { display: block; height: 100%; background: #6aa0ff; }
  .row { display: flex; justify-content: space-between; font-size: 14px; color: #ccc; }
  .warn { color: #ff9800; } .bad { color: #ff5252; } .good { color: #81c784; }
  details { margin-top: 6px; color: #aaa; font-size: 13px; }
  .err { color: #ff5252; margin-top: 8px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="nav"><a href="/">✨ 이로치</a><a id="navHum" href="#">💧 가습기</a><a class="on" href="/devices">🌡️ 기기</a><a href="https://pokedex-tracker-zeta.vercel.app" target="_blank" rel="noopener">📘 도감</a></div>
  <div id="room"></div>
  <div id="devs">불러오는 중...</div>
  <div class="sub" id="updated"></div>
</div>
<script>
const $ = id => document.getElementById(id);
$("navHum").href = location.protocol + "//" + location.hostname + ":8081/";
const tempClass = c => c == null ? "" : c >= 80 ? "bad" : c >= 65 ? "warn" : "good";
const pctClass = p => p == null ? "" : p >= 90 ? "bad" : p >= 75 ? "warn" : "";
const gb = b => (b / 1073741824).toFixed(1) + "GB";
function uptime(s) {
  const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
  return (d ? d + "일 " : "") + (h ? h + "시간 " : "") + m + "분";
}
function bar(label, pct, text) {
  if (pct == null) return "";
  return `<div class="row"><span>${label}</span><span class="${pctClass(pct)}">${text}</span></div>` +
         `<div class="bar"><i style="width:${Math.min(100, pct)}%"></i></div>`;
}
function device(d) {
  let h = `<div class="card"><div class="head"><b>${d.name}</b><span class="sub">${d.host || ""}</span></div>` +
          `<div class="sub">${d.role || ""}</div>`;
  if (!d.ok) return h + `<div class="err">${d.error || "응답 없음"}</div></div>`;
  h += `<div class="big">` +
       `<div><b class="${tempClass(d.cpu_temp)}">${d.cpu_temp != null ? d.cpu_temp.toFixed(0) + "°" : "-"}</b><span>CPU 온도</span></div>` +
       `<div><b class="${pctClass(d.cpu_percent)}">${d.cpu_percent != null ? Math.round(d.cpu_percent) + "%" : "-"}</b><span>CPU 사용</span></div>` +
       `</div>`;
  const m = d.memory;
  if (m) h += bar("메모리", m.percent, `${gb(m.used)} / ${gb(m.total)} (${Math.round(m.percent)}%)`);
  const k = d.disk;
  if (k) h += bar("디스크", k.percent, `${gb(k.used)} / ${gb(k.total)} (${Math.round(k.percent)}%)`);
  if (d.load) h += `<div class="row"><span>부하 (1·5·15분, 코어 ${d.cpus})</span><span>${d.load.join(" · ")}</span></div>`;
  h += `<div class="row"><span>켜진 지</span><span>${uptime(d.uptime)}</span></div>`;
  if (d.battery) h += `<div class="row"><span>배터리</span><span>${d.battery.percent}% · ${d.battery.status}</span></div>`;
  if (d.throttled) {
    const t = d.throttled;
    const txt = t.now.length ? t.now.join(", ") : (t.past ? "지금은 정상 (예전에 전압/온도 문제 있었음)" : "정상");
    h += `<div class="row"><span>전원·발열 제한</span><span class="${t.now.length ? "bad" : t.past ? "warn" : "good"}">${txt}</span></div>`;
  }
  if (d.temps && d.temps.length > 1)
    h += `<details><summary>센서별 온도 ${d.temps.length}개</summary>` +
         d.temps.map(t => `<div class="row"><span>${t.label}</span><span class="${tempClass(t.c)}">${t.c.toFixed(1)}°</span></div>`).join("") +
         `</details>`;
  return h + `</div>`;
}
async function refresh() {
  try {
    const s = await (await fetch("/system", {cache: "no-store"})).json();
    const r = s.room;
    $("room").innerHTML = r ? `<div class="card"><div class="head"><b>🏠 방 (가습기 센서)</b>` +
      `<span class="sub">${r.power ? "가습기 켜짐" : "가습기 꺼짐"}</span></div><div class="big">` +
      `<div><b>${r.temperature != null ? Number(r.temperature).toFixed(1) + "°" : "-"}</b><span>온도</span></div>` +
      `<div><b>${r.humidity != null ? r.humidity + "%" : "-"}</b><span>습도 (목표 ${r.target_humidity}%)</span></div>` +
      `</div></div>` : `<div class="card sub">가습기 센서 값을 못 읽었어요</div>`;
    $("devs").innerHTML = s.devices.map(device).join("");
    $("updated").textContent = "갱신 " + new Date(s.time * 1000).toLocaleTimeString();
  } catch (e) {
    $("devs").innerHTML = `<div class="err">홈서버에 연결할 수 없어요</div>`;
  }
}
refresh();
setInterval(refresh, 3000);
</script>
</body>
</html>
"""


# ---------------------------------------------------------------- 웹 페이지
PAGE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BDSP 리셋</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, -apple-system, "Apple SD Gothic Neo",
         "Noto Sans KR", sans-serif; background: #000; color: #eee;
         transition: background .3s; }
  body.alert { animation: blink 1s infinite; }
  @keyframes blink { 50% { background: #8a6d00; } }
  .wrap { max-width: 640px; margin: 0 auto; padding: 12px; }
  .screen.handheld { aspect-ratio: 5 / 6; max-width: 480px; margin: 0 auto; }  /* 3DS 위+아래 400x480 */
  .screen { position: relative; width: 100%; aspect-ratio: 16 / 9;
            background: #111; border-radius: 10px; overflow: hidden; }
  .screen img { width: 100%; height: 100%; object-fit: contain; display: block; }
  .soundbtn { font-size: 26px; width: 56px; height: 44px; border-radius: 10px; border: 0;
              background: #1b1b1b; color: #fff; }
  .soundbtn.on { background: #2a3a55; }
  .soundctl { display: flex; align-items: center; gap: 10px; }
  .soundctl input[type=range] { width: 120px; accent-color: #6aa0ff; }
  .hint { color: #888; font-size: 12px; }
  .screen .off { position: absolute; inset: 0; display: flex;
                 align-items: center; justify-content: center; color: #777; }
  .row { display: flex; align-items: baseline; justify-content: space-between;
         margin-top: 14px; }
  .rec { display: flex; gap: 10px; align-items: center; margin: 8px 0; }
  .rec img { width: 128px; border-radius: 6px; }
  .rec > div { flex: 1; min-width: 0; }
  .count { font-size: 56px; font-weight: 800; line-height: 1; }
  .label { color: #999; font-size: 14px; }
  .status { margin-top: 10px; padding: 12px; border-radius: 10px;
            font-size: 20px; font-weight: 700; text-align: center;
            background: #1b1b1b; }
  .detect { margin-top: 10px; color: #aaa; font-size: 14px; line-height: 1.6; }
  .buttons { display: flex; gap: 10px; margin-top: 14px; }
  .buttons button { flex: 1; padding: 18px 0; border: 0; border-radius: 12px;
                    font-size: 20px; font-weight: 700; color: #fff; }
  .pause { background: #c62828; } .resume { background: #2e7d32; }
  .quit { background: #555; }
  .hidden { display: none !important; }
  .buttons button:disabled { opacity: .3; }
  #capSel { flex: 1; min-width: 0; margin: 0 8px; padding: 8px; border-radius: 8px;
            background: #222; color: #eee; border: 1px solid #333; font-size: 14px; }
  .padrow { display: flex; align-items: center; justify-content: space-between;
            margin-top: 14px; padding: 10px 12px; background: #141414; border-radius: 10px; }
  .padrow button { padding: 10px 14px; border: 0; border-radius: 10px; font-size: 16px;
                   font-weight: 700; color: #fff; background: #2a3a55; }
  .gamepad { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-top: 8px;
             user-select: none; -webkit-user-select: none; touch-action: manipulation; }
  .gp { display: grid; grid-template-columns: repeat(3, 56px); grid-template-rows: repeat(3, 56px);
        gap: 6px; justify-content: center; }
  .gamepad button { border: 0; border-radius: 12px; background: #262626; color: #eee;
                    font-size: 18px; font-weight: 800; }
  .gamepad button:active, .gamepad button.held { background: #2a3a55; }
  .gp .ab { border-radius: 50%; }
  .gprow { grid-column: 1 / 3; display: flex; gap: 8px; justify-content: center; }
  .gprow button { flex: 1; max-width: 90px; height: 44px; }
  .padmsg { min-height: 18px; margin-top: 8px; font-size: 13px; color: #ffb74d; text-align: center; }
  .shot { margin-top: 16px; }
  .log { margin-top: 18px; color: #aaa; }
  .log summary { padding: 8px 0; font-size: 15px; }
  .log pre { background: #111; padding: 10px; border-radius: 8px;
             font-size: 11px; white-space: pre-wrap; max-height: 300px;
             overflow-y: auto; }
  .log .buttons button { font-size: 16px; padding: 12px 0; }
  .shot img, .shot video { width: 100%; border-radius: 10px; }
  .rec video { width: 100%; border-radius: 8px; margin-top: 6px; }
  .target { align-items: center; }
  .target b { color: #eee; font-size: 18px; margin-left: 6px; }
  .nav { display: flex; gap: 8px; margin-bottom: 12px; }
  .nav a { flex: 1; text-align: center; padding: 10px 0; border-radius: 10px;
           background: #1b1b1b; color: #aaa; text-decoration: none; font-weight: 700; }
  .nav a.on { background: #2a3a55; color: #fff; }
  .sidecol { display: flex; flex-direction: column; align-items: flex-end; gap: 2px; }
  .sprite { width: 112px; height: 112px; image-rendering: pixelated; margin: -12px -8px 0 0; }
  .mtabs { display: flex; gap: 6px; margin: -4px 0 12px; overflow-x: auto; }
  .mtabs a { flex: 1; min-width: 80px; text-align: center; padding: 8px 6px; border-radius: 10px;
             background: #161616; color: #999; text-decoration: none; font-size: 14px; font-weight: 700;
             border: 1px solid #262626; white-space: nowrap; }
  .mtabs a.on { background: #263238; color: #fff; border-color: #4f6d7a; }
  .mtabs a .st { display: block; font-size: 11px; font-weight: 400; color: #888; }
  .mnote { background: #2a2410; color: #ffd54f; border-radius: 10px; padding: 10px 12px;
           margin-bottom: 12px; font-size: 14px; }
  .target select { font-size: 16px; padding: 6px 8px; border-radius: 8px;
                   background: #1b1b1b; color: #eee; border: 1px solid #444; }
</style>
</head>
<body>
<div class="wrap">
  <div class="nav"><a class="on" href="/">✨ 이로치</a><a id="navHum" href="#">💧 가습기</a><a href="/devices">🌡️ 기기</a><a href="https://pokedex-tracker-zeta.vercel.app" target="_blank" rel="noopener">📘 도감</a></div>
  <div class="mtabs hidden" id="machineTabs"></div>
  <div class="mnote hidden" id="machineNote"></div>
  <div class="screen" id="screenBox">
    <img id="preview" alt="">
    <div class="off" id="off">캡처 화면 없음 (매크로가 꺼져 있나요?)</div>
  </div>

  <div class="row target">
    <div class="label">게임 소리 <span class="hint" id="soundHint"></span></div>
    <div class="soundctl">
      <input type="range" id="volume" min="0" max="200" step="5" value="100" title="음량">
      <span class="hint" id="volText">100%</span>
      <button class="soundbtn" id="btnSound" title="게임 소리 켜기/끄기">🔇</button>
    </div>
  </div>

  <div class="row target">
    <div class="label">리셋 대상 <b id="targetLabel">-</b>
      <span class="hint" id="targetHint"></span></div>
    <select id="targetSel" title="매크로가 꺼져 있을 때만 바꿀 수 있어요"></select>
  </div>

  <div class="row">
    <div>
      <div class="label">리셋 횟수</div>
      <div class="count" id="count">-</div>
      <div class="label" id="speed"></div>
      <div class="label" id="total"></div>
    </div>
    <div class="sidecol">
      <img id="sprite" class="sprite hidden" alt="" title="이로치 모습">
      <div class="label" id="chance"></div>
    </div>
  </div>

  <div class="status" id="status">불러오는 중...</div>
  <div class="detect" id="detect"></div>

  <div class="buttons">
    <button class="resume" id="btnStart">▶ 매크로 시작</button>
    <button class="pause"  id="btnPause">■ 정지</button>
  </div>
  <div class="buttons">
    <button class="quit" id="btnQuit">✕ 프로그램 종료</button>
  </div>

  <div class="padrow" id="padRow">
    <div class="label">🎮 컨트롤러 <b id="padState">-</b></div>
    <button id="btnPadConnect">컨트롤러 연결</button>
  </div>
  <div class="padrow" id="capRow">
    <div class="label">📺 캡처보드</div>
    <select id="capSel" title="매크로가 화면을 받을 장치"></select>
    <button id="btnRecapture">다시 찾기</button>
  </div>

  <details class="log" id="padBox">
    <summary>🎮 컨트롤러 직접 조작</summary>
    <div class="gamepad">
      <div class="gprow">
        <button data-b="ZL">ZL</button><button data-b="L">L</button>
        <button data-b="R">R</button><button data-b="ZR">ZR</button>
      </div>
      <div class="gp">
        <span></span><button data-b="DPAD_UP" data-repeat>▲</button><span></span>
        <button data-b="DPAD_LEFT" data-repeat>◀</button><span></span>
        <button data-b="DPAD_RIGHT" data-repeat>▶</button>
        <span></span><button data-b="DPAD_DOWN" data-repeat>▼</button><span></span>
      </div>
      <div class="gp">
        <span></span><button class="ab" data-b="X">X</button><span></span>
        <button class="ab" data-b="Y">Y</button><span></span>
        <button class="ab" data-b="A">A</button>
        <span></span><button class="ab" data-b="B">B</button><span></span>
      </div>
      <div class="gprow">
        <button data-b="MINUS">−</button><button data-b="CAPTURE">●</button>
        <button data-b="HOME">⌂</button><button data-b="PLUS">＋</button>
      </div>
    </div>
    <div class="padmsg" id="padMsg"></div>
  </details>

  <div class="padrow">
    <div class="label">📘 포켓몬 도감 트래커</div>
    <button onclick="window.open('https://pokedex-tracker-zeta.vercel.app', '_blank')">열기</button>
  </div>

  <details class="log" id="logBox">
    <summary>로그 보기 / 고급</summary>
    <pre id="log">불러오는 중...</pre>
    <div class="buttons">
      <button class="quit" id="btnBt">블루투스 재시작</button>
      <button class="pause" id="btnKill">강제 종료</button>
    </div>
  </details>

  <div class="shot hidden" id="shotBox">
    <div id="clipBox" class="hidden">
      <div class="label">멈추기 직전 장면 (약 20초, 반짝임이 있었는지 확인)</div>
      <video id="clip" controls muted loop playsinline preload="auto"></video>
      <div class="label">재생 속도
        <select id="clipRate">
          <option value="0.25">0.25배</option><option value="0.5">0.5배</option>
          <option value="1" selected>보통</option>
        </select>
      </div>
    </div>
    <div class="label">멈췄을 때 화면</div>
    <img id="shot" alt="">
    <div class="buttons">
      <button class="resume" id="btnSaveShiny">✨ 이로치로 기록 저장</button>
    </div>
    <div class="label" id="saveMsg"></div>
  </div>

  <details class="log" id="recBox">
    <summary>✨ 이로치 기록</summary>
    <div id="records">불러오는 중...</div>
  </details>
</div>

<script>
const STATES = {
  running:      ["실행 중 · 화면 인식 켜짐", "#81c784"],
  paused:       ["일시정지 · 게임 화면 그대로 두세요", "#ffd54f"],
  shiny:        ["★ 이로치 의심! 화면을 확인하세요 ★", "#ffeb3b"],
  check:        ["화면 인식 실패 · 게임 화면을 확인하세요", "#ff9800"],
  connecting:   ["스위치에 자동 연결 중...", "#ffd54f"],
  pairing:      ["새 연결 필요 · 스위치에서 '그립/순서 변경' 화면을 열어 주세요", "#ffd54f"],
  reconnecting: ["연결이 끊겨 다시 연결하는 중...", "#ffd54f"],
  nocapture:    ["캡처보드 화면 없음 · 다시 찾는 중 (버튼은 안 눌러요)", "#ff9800"],
  stopped:      ["매크로 꺼짐", "#888"],
};
const $ = id => document.getElementById(id);
$("navHum").href = location.protocol + "//" + location.hostname + ":8081/";
// 기기(스위치 여러 대 + DS 등): 주소의 ?m=<기기 id>. 모든 요청에 붙인다 (없으면 첫 스위치)
const MACHINE = new URLSearchParams(location.search).get("m") || "";
const u = p => !MACHINE ? p : p + (p.includes("?") ? "&" : "?") + "m=" + encodeURIComponent(MACHINE);
const _fetch = window.fetch.bind(window);
window.fetch = (p, o) => _fetch(typeof p === "string" && p.startsWith("/") ? u(p) : p, o);
let machinesKey = "";
function renderMachines(s) {
  const list = s.machines || [];
  $("machineTabs").classList.toggle("hidden", list.length < 2);
  const key = JSON.stringify(list) + s.machine;
  if (key !== machinesKey) {
    machinesKey = key;
    $("machineTabs").innerHTML = list.map(m =>
      `<a href="${m.id === "main" ? "/" : "/?m=" + encodeURIComponent(m.id)}" class="${m.id === s.machine ? "on" : ""}">` +
      `${m.label}<span class="st">${m.platform_label}</span></a>`).join("");
  }
  const notSwitch = s.machine_platform && s.machine_platform !== "switch";
  $("machineNote").classList.toggle("hidden", !notSwitch);
  if (notSwitch) $("machineNote").textContent =
    `${s.machine_label} 매크로는 아직 준비 중이에요. 캡처·버튼 장치를 연결하면 여기서 보고 조작하게 돼요.`;
  $("padBox").classList.toggle("hidden", !!notSwitch);
  $("padRow").classList.toggle("hidden", !!notSwitch);
}
// 휴대폰·태블릿: 컨트롤러 직접 조작 패널을 게임 화면 바로 아래로 (화면 보면서 누르기 쉽게)
if (window.matchMedia("(max-width: 800px), (pointer: coarse)").matches)
  $("screenBox").after($("padBox"));
let lastState = null;
let currentLabel = "";
let currentReady = true;

const PAD_STATES = {
  connected: ["연결됨", "#81c784"], pairing: ["연결 대기 (그립/순서 변경 화면 필요)", "#ffd54f"],
  connecting: ["연결 중", "#ffd54f"], reconnecting: ["다시 연결 중", "#ffd54f"],
  initializing: ["준비 중", "#ffd54f"], starting: ["준비 중", "#ffd54f"],
  crashed: ["멈춤 · 연결 버튼을 눌러 주세요", "#ff5252"],
  unreachable: ["Pi에 연결 안 됨", "#ff5252"], none: ["Pi 단독 모드", "#888"],
};
let macroState = "stopped";

async function refresh() {
  try {
    const s = await (await fetch("/status", {cache: "no-store"})).json();
    $("count").textContent = s.count.toLocaleString();
    const sp = s.speed;
    $("speed").textContent = !sp ? "" : sp.per_hour
      ? `시간당 약 ${Math.round(sp.per_hour)}회 · 1회 ${Math.floor(sp.avg_sec / 60)}분 ${sp.avg_sec % 60}초 · 최근 1시간 ${sp.last_hour}회`
      : `최근 1시간 ${sp.last_hour}회`;
    $("chance").textContent = "누적 확률 " + s.chance.toFixed(1) + "%";
    const tt = s.total ? s.total.sec : 0, td = Math.floor(tt / 86400), th = Math.floor(tt % 86400 / 3600);
    $("total").textContent = !s.total ? "" : "총 소요 시간 " + (s.total.estimated ? "약 " : "")
      + (td ? td + "일 " : "") + (td || th ? th + "시간 " : "") + Math.floor(tt % 3600 / 60) + "분";
    const [text, color] = STATES[s.state] || [s.state, "#eee"];
    $("status").textContent = text;
    $("status").style.color = color;
    document.body.classList.toggle("alert", s.state === "shiny");
    document.title = s.state === "shiny" ? "★ 이로치! ★" : "BDSP 리셋 " + s.count;

    macroState = s.state;
    const paused = ["paused", "shiny", "check"].includes(s.state);
    $("btnStart").disabled = !(s.state === "stopped" || paused);
    $("btnStart").textContent = paused ? "▶ 재개" : "▶ 매크로 시작";
    $("btnPause").disabled = !["running", "reconnecting"].includes(s.state);
    $("btnQuit").disabled = s.state === "stopped";
    const [pt, pc] = PAD_STATES[s.pad] || [s.pad, "#eee"];
    $("padState").textContent = pt;
    $("padState").style.color = pc;

    currentLabel = s.label;
    currentReady = s.targets.some(t => t.name === s.target && t.ready);
    renderMachines(s);
    const spr = $("sprite");
    spr.classList.toggle("hidden", !s.dex);
    if (s.dex && spr.dataset.dex !== String(s.dex)) { spr.src = "/sprite/" + s.dex + ".gif"; spr.dataset.dex = s.dex; }
    $("screenBox").classList.toggle("handheld",
      !!(s.machine_platform || s.platform) && (s.machine_platform || s.platform) !== "switch");
    $("targetLabel").textContent = s.platform_label ? `${s.label} · ${s.platform_label}` : s.label;
    const sel = $("targetSel");
    if (!sel.options.length) {
      for (const t of s.targets) {
        const o = document.createElement("option");
        o.value = t.name;
        o.textContent = (t.platform_label ? `[${t.platform_label}] ` : "") + t.label + (t.ready ? "" : " (준비 전)");
        sel.appendChild(o);
      }
    }
    if (document.activeElement !== sel) sel.value = s.target;
    sel.disabled = s.state !== "stopped";
    $("targetHint").textContent = sel.disabled ? "(매크로를 종료하면 바꿀 수 있어요)" : "";
    if (!soundEl) $("soundHint").textContent = s.audio_ready ? "" : "(서버에 ffmpeg 설치 필요)";

    const d = s.detect;
    const [c1, c2] = s.color_names;
    $("detect").innerHTML = d
      ? `마지막 판별 (${d.count}번째): <b>${d.result}</b><br>` +
        (d.delta2 ? `등장 ${d.delta || "-"}초 · 다음 대사 ${d.delta2}초 · ` +
                    `${c1} ${d.blue} · ${c2} ${d.teal}` : "")
      : "";

    $("off").classList.toggle("hidden", s.preview_live);

    const alert = ["shiny", "check"].includes(s.state);
    $("shotBox").classList.toggle("hidden", !(alert && s.shot));
    if (!alert) { $("btnSaveShiny").disabled = false; $("saveMsg").textContent = ""; }
    $("clipBox").classList.toggle("hidden", !(alert && s.clip));
    if (alert && s.clip && $("clip").dataset.name !== s.clip) {
      $("clip").src = u("/clip.mp4?n=" + encodeURIComponent(s.clip));
      $("clip").dataset.name = s.clip;
      $("clip").playbackRate = Number($("clipRate").value);
      $("clip").play().catch(() => {});
    }
    if (!alert && $("clip").dataset.name) { $("clip").pause(); $("clip").removeAttribute("src"); $("clip").dataset.name = ""; }
    if (alert && s.shot && $("shot").dataset.name !== s.shot) {
      $("shot").src = u("/shot.jpg?n=" + encodeURIComponent(s.shot));
      $("shot").dataset.name = s.shot;
    }
    if (s.state === "shiny" && lastState !== "shiny" && navigator.vibrate)
      navigator.vibrate([400, 200, 400, 200, 800]);
    lastState = s.state;
  } catch (e) {
    $("status").textContent = "Pi에 연결할 수 없어요";
    $("status").style.color = "#ff5252";
  }
}

// 미리보기: 실시간 스트림(MJPEG). 끊기면 몇 초 뒤 다시 연결
function startStream() {
  const el = $("preview");
  el.onerror = () => { setTimeout(startStream, 3000); };
  el.src = u("/stream.mjpg?t=" + Date.now());
}

// 게임 소리: 압축 없는 PCM 을 받아 Web Audio 로 바로 재생 (지연 최소화)
let soundEl = null;   // {ctx, ctrl, gain}
const volEl = $("volume");
volEl.value = localStorage.getItem("bdspVolume") || "100";
function applyVolume() {
  $("volText").textContent = volEl.value + "%";
  localStorage.setItem("bdspVolume", volEl.value);
  if (soundEl) soundEl.gain.gain.value = volEl.value / 100;
}
volEl.oninput = applyVolume;
applyVolume();
function soundOff(msg) {
  if (soundEl) { soundEl.ctrl.abort(); soundEl.ctx.close(); soundEl = null; }
  $("btnSound").textContent = "🔇";
  $("btnSound").classList.remove("on");
  $("soundHint").textContent = msg || "";
}
async function soundOn() {
  const RATE = 24000, LEAD = 0.08, MAX_LAG = 0.35;
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const ctrl = new AbortController();
  const gain = ctx.createGain();
  gain.gain.value = volEl.value / 100;
  gain.connect(ctx.destination);
  soundEl = {ctx, ctrl, gain};
  $("btnSound").textContent = "🔊";
  $("btnSound").classList.add("on");
  $("soundHint").textContent = "";
  let next = 0;
  // 서버가 재시작되거나 스트림이 끊기면 켜져 있는 동안 계속 다시 연결
  while (soundEl && soundEl.ctx === ctx) {
    let rest = new Uint8Array(0);
    try {
      const r = await fetch("/audio.pcm?t=" + Date.now(), {signal: ctrl.signal});
      if (!r.ok) throw new Error(r.status);
      const reader = r.body.getReader();
      while (true) {
        const {value, done} = await reader.read();
        if (done) break;
        let bytes = value;
        if (rest.length) { const m = new Uint8Array(rest.length + value.length); m.set(rest); m.set(value, rest.length); bytes = m; }
        const usable = bytes.length - (bytes.length % 4);
        rest = bytes.slice(usable);
        if (!usable) continue;
        const pcm = new Int16Array(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + usable));
        const n = pcm.length / 2;
        const buf = ctx.createBuffer(2, n, RATE);
        const L = buf.getChannelData(0), R = buf.getChannelData(1);
        for (let i = 0; i < n; i++) { L[i] = pcm[2*i] / 32768; R[i] = pcm[2*i+1] / 32768; }
        const now = ctx.currentTime;
        if (next < now + 0.01 || next > now + MAX_LAG) next = now + LEAD;   // 밀리면 따라잡기
        const src = ctx.createBufferSource();
        src.buffer = buf; src.connect(gain); src.start(next);
        next += buf.duration;
      }
    } catch (e) {
      if (ctrl.signal.aborted) return;
    }
    if (!(soundEl && soundEl.ctx === ctx)) return;
    $("soundHint").textContent = "(소리 다시 연결 중...)";
    await new Promise(res => setTimeout(res, 1500));
    if (soundEl && soundEl.ctx === ctx) $("soundHint").textContent = "";
  }
}
$("btnSound").onclick = () => { if (soundEl) soundOff(); else soundOn(); };

// 예전 방식: 한 장 다 받으면 다음 장 요청 (스트림을 못 쓰는 경우용)
function nextFrame() {
  const img = new Image();
  img.onload = () => { $("preview").src = img.src; setTimeout(nextFrame, 300); };
  img.onerror = () => setTimeout(nextFrame, 1000);
  img.src = u("/preview.png?t=" + Date.now());
}

async function loadRecords() {
  try {
    const recs = await (await fetch("/shiny/records")).json();
    $("records").innerHTML = recs.length ? recs.slice().reverse().map(r =>
      `<div class="rec">${r.img ? `<img src="/shiny/img?n=${encodeURIComponent(r.img)}" alt="">` : ""}` +
      `<div><b>${r.label}</b> · ${Number(r.count).toLocaleString()}번째 리셋<br>` +
      `<span class="label">${r.time}</span>` +
      (r.clip ? `<video src="/shiny/clip?n=${encodeURIComponent(r.clip)}" controls muted playsinline preload="metadata"></video>` : "") +
      `</div></div>`).join("")
      : '<div class="label">아직 저장한 이로치가 없어요</div>';
  } catch (e) { $("records").textContent = "기록을 불러오지 못했어요"; }
}
$("clipRate").onchange = () => { $("clip").playbackRate = Number($("clipRate").value); };
$("recBox").addEventListener("toggle", () => { if ($("recBox").open) loadRecords(); });
$("btnSaveShiny").onclick = async () => {
  const r = await (await fetch("/shiny/save", {method: "POST"})).json();
  $("saveMsg").textContent = r.msg;
  if (r.ok) { $("btnSaveShiny").disabled = true; loadRecords(); }
};

async function post(path) {
  await fetch(path, {method: "POST"});
  refresh();
}
$("btnPause").onclick  = () => post("/pause");
$("btnQuit").onclick = () => {
  if (confirm("매크로 프로그램을 종료할까요?\n(다시 쓰려면 '매크로 시작')")) post("/quit");
};
$("btnStart").onclick = () => {
  if (["paused", "shiny", "check"].includes(macroState)) {
    if (confirm("다시 리셋을 시작할까요?\n이로치를 이미 잡았는지 꼭 확인하세요!"))
      post("/resume");
    return;
  }
  if (!currentReady) {
    alert(`${currentLabel}은(는) 아직 준비 전이에요.\n녹화로 기준값을 먼저 잡아야 해요.`);
    return;
  }
  if (confirm(`매크로를 시작할까요?\n게임이 ${currentLabel} 앞에서 저장된 상태인지 확인하세요.`))
    post("/start");
};
$("targetSel").onchange = async () => {
  const sel = $("targetSel");
  const label = sel.options[sel.selectedIndex].textContent;
  if (confirm(`리셋 대상을 ${label}(으)로 바꿀까요?\n` +
              "게임 세이브도 그 포켓몬 앞으로 바꿔야 해요. 횟수와 기록은 대상별로 따로 저장돼요."))
    await post("/target?name=" + encodeURIComponent(sel.value));
  sel.blur();
  refresh();
};
$("btnBt").onclick = () => {
  if (confirm("블루투스를 재시작할까요?")) post("/bt-restart");
};
$("btnKill").onclick = () => {
  if (confirm("매크로를 강제로 끌까요?\n(종료 버튼이 안 먹힐 때만 쓰세요)")) post("/kill");
};

// 캡처보드 다시 찾기 (USB 포트를 옮겨 꽂았을 때)
async function loadCaptures() {
  const j = await (await fetch("/capture/list", {cache: "no-store"})).json().catch(() => null);
  if (!j) return;
  const sel = $("capSel");
  sel.innerHTML = "";
  const add = (value, text) => { const o = document.createElement("option"); o.value = value; o.textContent = text; sel.appendChild(o); };
  add("", "자동" + (j.auto != null ? ` (지금 video${j.auto})` : " (못 찾음)"));
  for (const d of j.devices)
    add(d.id, `video${d.num} · ${d.name}` + (d.port ? ` · USB ${d.port}` : "") + (d.capture ? "" : " (카메라)"));
  if (j.chosen && ![...sel.options].some(o => o.value === j.chosen)) add(j.chosen, j.chosen + " (지금 없음)");
  sel.value = j.chosen || "";
}
$("capSel").onchange = async () => {
  $("padMsg").textContent = "캡처 장치 바꾸는 중...";
  const r = await fetch("/capture/select?dev=" + encodeURIComponent($("capSel").value), {method: "POST"});
  const j = await r.json().catch(() => ({}));
  $("padMsg").textContent = j.msg || "바꾸기 실패";
  loadCaptures();
};
$("btnRecapture").onclick = async () => {
  $("padMsg").textContent = "캡처보드 찾는 중...";
  const r = await fetch("/capture/rescan", {method: "POST"});
  const j = await r.json().catch(() => ({}));
  $("padMsg").textContent = j.msg || "요청 실패";
  loadCaptures();
};
loadCaptures();

// 컨트롤러 연결 / 직접 조작
$("btnPadConnect").onclick = async () => {
  const st = $("padState").textContent;
  let mode = "pair";
  if (st === "연결됨") {
    if (!confirm("이미 연결돼 있어요. 새로 페어링할까요?\n(스위치에서 '그립/순서 변경' 화면을 열어야 해요)")) return;
  } else if (!confirm("컨트롤러를 연결할까요?\n예전 스위치에 자동으로 붙어 보고, 안 되면 새로 페어링해요.\n" +
                      "(새 페어링은 스위치에서 '그립/순서 변경' 화면이 필요해요)")) return;
  else mode = "reconnect";
  $("padMsg").textContent = "연결 요청 중...";
  const r = await fetch("/pad/connect?mode=" + mode, {method: "POST"});
  const j = await r.json().catch(() => ({}));
  $("padMsg").textContent = j.ok ? "요청했어요. 스위치에서 '그립/순서 변경' 화면을 열어 두세요."
                                 : (j.error || "연결 요청 실패");
  refresh();
};
async function padPress(b) {
  const r = await fetch("/pad/press?button=" + b, {method: "POST"});
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    $("padMsg").textContent = j.error || "입력 실패";
    return false;
  }
  $("padMsg").textContent = "";
  return true;
}
document.querySelectorAll(".gamepad button").forEach(btn => {
  let timer = null;
  const stop = () => { clearInterval(timer); timer = null; btn.classList.remove("held"); };
  btn.addEventListener("pointerdown", async e => {
    e.preventDefault();
    btn.classList.add("held");
    const ok = await padPress(btn.dataset.b);
    if (ok && btn.hasAttribute("data-repeat") && btn.classList.contains("held"))
      timer = setInterval(() => padPress(btn.dataset.b), 180);   // 방향키는 누르고 있으면 반복
  });
  ["pointerup", "pointerleave", "pointercancel"].forEach(ev => btn.addEventListener(ev, stop));
});
// 컴퓨터 키보드: 패널이 열려 있을 때 방향키 = 십자키, Z=A X=B A=Y S=X, Enter=+, H=HOME
const KEYS = {ArrowUp: "DPAD_UP", ArrowDown: "DPAD_DOWN", ArrowLeft: "DPAD_LEFT", ArrowRight: "DPAD_RIGHT",
              z: "A", x: "B", s: "X", a: "Y", Enter: "PLUS", h: "HOME", q: "L", w: "R"};
document.addEventListener("keydown", e => {
  if (!$("padBox").open || e.target.tagName === "SELECT" || e.target.tagName === "INPUT") return;
  const b = KEYS[e.key];
  if (!b) return;
  e.preventDefault();
  padPress(b);
});

async function loadLog() {
  if (!$("logBox").open) return;
  const t = await (await fetch("/log", {cache: "no-store"})).text();
  const pre = $("log");
  const atBottom = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 5;
  pre.textContent = t;
  if (atBottom) pre.scrollTop = pre.scrollHeight;
}
setInterval(loadLog, 3000);
$("logBox").addEventListener("toggle", loadLog);

refresh();
setInterval(refresh, 1000);
startStream();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------- 서버
def touch(path):
    with open(path, "w") as f:
        f.write("1")


def write_text(path, text):
    with open(path, "w") as f:
        f.write(text)


def remove(path):
    try:
        os.remove(path)
    except (FileNotFoundError, PermissionError):
        pass


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass   # 접속 기록은 남기지 않음

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_video(self, path):
        """mp4 전송. 휴대폰 브라우저(특히 사파리)는 Range 요청을 해서 그것도 처리"""
        try:
            with open(path, "rb") as f:
                data = f.read()
        except (FileNotFoundError, TypeError):
            self.send(404, b"not found", "text/plain")
            return
        total = len(data)
        rng = self.headers.get("Range", "")
        start, end = 0, total - 1
        if rng.startswith("bytes="):
            a, _, b = rng[6:].split(",")[0].partition("-")
            try:
                if a:
                    start = int(a)
                    end = int(b) if b else total - 1
                else:
                    start = max(0, total - int(b))
                end = min(end, total - 1)
            except ValueError:
                start, end = 0, total - 1
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total}")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data[start:end + 1])

    def send_file(self, path, ctype):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except (FileNotFoundError, TypeError):
            self.send(404, b"not found", "text/plain")
            return
        self.send(200, data, ctype)

    def stream(self):
        """MJPEG 스트림: 매크로가 새 JPEG 를 쓸 때마다 보냄 (브라우저 img 태그로 재생)"""
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        last_mtime = None
        idle_since = time.time()
        try:
            while True:
                try:
                    mtime = os.path.getmtime(MF()["preview_jpg"])
                except OSError:
                    mtime = None
                if mtime is not None and mtime != last_mtime:
                    with open(MF()["preview_jpg"], "rb") as f:
                        data = f.read()
                    last_mtime = mtime
                    idle_since = time.time()
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n"
                                     + f"Content-Length: {len(data)}\r\n\r\n".encode()
                                     + data + b"\r\n")
                    self.wfile.flush()
                elif time.time() - idle_since > 60:
                    return      # 1분 동안 새 화면이 없으면 끊음 (페이지가 다시 연결)
                time.sleep(1 / STREAM_MAX_FPS)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def audio(self):
        """게임 소리 MP3 스트림 (듣는 동안만 캡처보드 소리를 녹음)"""
        hub = audio_hub()
        q = hub.subscribe() if hub else None
        if q is None:
            self.send(503, b"audio not available", "text/plain")
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("X-Audio-Rate", str(AUDIO_RATE))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            started = time.time()
            while True:
                with hub.lock:
                    data = b"".join(q)
                    q.clear()
                if data:
                    self.wfile.write(data)
                    self.wfile.flush()
                elif not hub.alive() and time.time() - started > 2:
                    return      # ffmpeg 가 꺼짐 (장치 없음 등)
                time.sleep(0.01)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            hub.unsubscribe(q)

    def set_machine(self):
        """?m=<기기 id> (없거나 모르는 기기면 main)"""
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        mid = q.get("m", [""])[0]
        _ctx.mid = mid if mid and machines.get(HOME, mid) else machines.MAIN

    def do_OPTIONS(self):
        # 시드 도구(노트북 localhost:5179)에서 /frlg/* 로 보내기 전 확인 요청
        frlg_web.options(self)

    def do_GET(self):
        self.set_machine()
        path = self.path.split("?")[0]
        if frlg_web.handle_get(self, path, HOME):
            return
        if path == "/":
            self.send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/status":
            body = json.dumps(get_status(), ensure_ascii=False).encode("utf-8")
            self.send(200, body, "application/json; charset=utf-8")
        elif path == "/capture/list":
            found = machines.find_captures()
            body = json.dumps({"devices": machines.list_videos(),
                               "chosen": machines.chosen_device(HOME, MID()),
                               "auto": found[0][0] if found else None}, ensure_ascii=False).encode("utf-8")
            self.send(200, body, "application/json; charset=utf-8")
        elif path == "/system":
            body = json.dumps(system_status(), ensure_ascii=False).encode("utf-8")
            self.send(200, body, "application/json; charset=utf-8")
        elif path == "/devices":
            self.send(200, DEVICES_PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/preview.png":
            self.send_file(MF()["preview_png"], "image/png")
        elif path == "/preview.jpg":
            self.send_file(MF()["preview_jpg"], "image/jpeg")
        elif path == "/stream.mjpg":
            self.stream()
        elif path == "/tenlines":
            self.send_response(302)
            self.send_header("Location", "/tenlines/?page=2")
            self.end_headers()
        elif path.startswith("/tenlines/"):
            f = tenlines_file(path)
            if f is None:
                self.send(404, b"not found", "text/plain")
            else:
                self.send_file(f, STATIC_TYPES.get(os.path.splitext(f)[1].lower(),
                                                   "application/octet-stream"))
        elif path in ("/audio.pcm", "/audio.mp3"):
            self.audio()
        elif path.startswith("/sprite/") and path[-4:] in (".png", ".gif"):
            f = sprite_file(path[len("/sprite/"):-4], anim=path.endswith(".gif"))
            if f:
                with open(f, "rb") as fh:
                    data = fh.read()
                self.send_response(200)
                self.send_header("Content-Type", "image/gif" if f.endswith(".gif") else "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=86400")
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send(404, b"not found", "text/plain")
        elif path == "/shot.jpg":
            self.send_file(latest_shot(), "image/jpeg")
        elif path == "/clip.mp4":
            self.send_video(shot_clip(latest_shot()))
        elif path == "/shiny/clip":
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            name = os.path.basename(q.get("n", [""])[0])
            self.send_video(os.path.join(RECORDS_DIR, name) if name.endswith(".mp4") else None)
        elif path == "/shiny/records":
            body = json.dumps(load_records(), ensure_ascii=False).encode("utf-8")
            self.send(200, body, "application/json; charset=utf-8")
        elif path == "/shiny/img":
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            name = os.path.basename(q.get("n", [""])[0])
            f = os.path.join(RECORDS_DIR, name)
            if name.endswith(".jpg") and os.path.isfile(f):
                self.send_file(f, "image/jpeg")
            else:
                self.send(404, b"not found", "text/plain")
        elif path == "/log":
            self.send(200, service_log().encode("utf-8"),
                      "text/plain; charset=utf-8")
        else:
            self.send(404, b"not found", "text/plain")

    def pad_post(self, path):
        """컨트롤러 연결 / 직접 입력. 처리했으면 True"""
        if path not in ("/pad/connect", "/pad/press"):
            return False
        c = pad_client()
        if c is None:
            self.send(400, '{"ok": false, "error": "Pi 컨트롤러 서버 없음"}'.encode(),
                      "application/json")
            return True
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        try:
            if path == "/pad/connect":
                if query.get("mode", [""])[0] == "reconnect":
                    ok = c.reconnect(30)
                    if not ok:
                        c.pair()
                else:
                    c.pair()
            else:
                state = get_status()["state"]
                if state in MANUAL_BLOCKED:
                    raise bdsp_pad.PadError("매크로가 실행 중이라 직접 입력은 막혀 있어요. 먼저 정지하세요.")
                button = query.get("button", [""])[0]
                if button not in bdsp_pad.ALL_BUTTONS:
                    raise bdsp_pad.PadError("모르는 버튼")
                c.press(button, down=0.08)
        except bdsp_pad.PadError as e:
            body = json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)
            self.send(409, body.encode("utf-8"), "application/json; charset=utf-8")
            return True
        _pad_states[MID()] = c.state()
        self.send(200, b'{"ok": true}', "application/json")
        return True

    def do_POST(self):
        self.set_machine()
        path = self.path.split("?")[0]
        if self.pad_post(path):
            return
        if frlg_web.handle_post(self, path, HOME):
            return
        if path == "/capture/select":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            dev = (q.get("dev") or [""])[0].strip()
            ok = not dev or any(dev == d["id"] for d in machines.list_videos())
            if ok:
                f = MF()["capture_choice"]
                if dev:
                    write_text(f, dev)
                else:
                    remove(f)
                if service_active():
                    touch(MF()["recapture"])
                msg = (f"{dev} 로 바꿨어요." if dev else "자동으로 찾게 했어요.") + \
                      (" 매크로가 바로 다시 열어요." if service_active() else " 매크로를 시작하면 이걸로 열어요.")
            else:
                msg = "그 장치가 지금 안 보여요."
            body = json.dumps({"ok": ok, "msg": msg}, ensure_ascii=False).encode("utf-8")
            self.send(200 if ok else 400, body, "application/json; charset=utf-8")
            return
        if path == "/capture/rescan":
            found = machines.find_captures()
            if service_active():
                touch(MF()["recapture"])
                msg = "매크로가 캡처보드를 다시 찾아 열어요 (몇 초 걸려요). "
            else:
                msg = "매크로가 꺼져 있어요. 시작하면 자동으로 찾아요. "
            msg += ("찾은 장치: " + ", ".join(f"/dev/video{n} ({name})" for n, name in found)
                    if found else "꽂힌 캡처보드가 안 보여요. 케이블을 확인해 주세요.")
            body = json.dumps({"ok": bool(found), "msg": msg}, ensure_ascii=False).encode("utf-8")
            self.send(200, body, "application/json; charset=utf-8")
            return
        if path == "/shiny/save":
            ok, msg = save_shiny_record()
            body = json.dumps({"ok": ok, "msg": msg}, ensure_ascii=False).encode("utf-8")
            self.send(200, body, "application/json; charset=utf-8")
            return
        if path == "/pause":
            touch(MF()["pause"])
        elif path == "/resume":
            remove(MF()["pause"])
        elif path == "/quit":
            if read_text(MF()["state"], "stopped") != "stopped":
                touch(MF()["quit"])
        elif path == "/start":
            if MACHINE().get("platform", "switch") != "switch":
                body = json.dumps({"ok": False, "error": f"{MACHINE()['label']} 매크로는 아직 준비 중이에요"},
                                  ensure_ascii=False).encode("utf-8")
                self.send(409, body, "application/json; charset=utf-8")
                return
            if not service_active():
                remove(MF()["pause"])
                remove(MF()["quit"])
                sudo_systemctl("start", SERVICE())
        elif path == "/kill":
            sudo_systemctl("stop", SERVICE())
        elif path == "/bt-restart":
            if machine_pad_url():
                token = bdsp_pad.read_token(f"{HOME}/bdsp_pad_token.txt") or ""
                try:
                    bdsp_pad.RemoteController(machine_pad_url(), token).restart_bluetooth()
                except bdsp_pad.PadError:
                    self.send(502, b'{"ok": false}', "application/json")
                    return
            else:
                sudo_systemctl("restart", "bluetooth")
        elif path == "/target":
            # 매크로는 시작할 때만 대상을 읽으므로 꺼져 있을 때만 바꾼다
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            name = query.get("name", [""])[0]
            if (service_active() or name not in bdsp_targets.TARGETS
                    or not platform_fits(bdsp_targets.TARGETS[name], MACHINE())):
                self.send(409, b'{"ok": false}', "application/json")
                return
            with open(MF()["target"], "w") as f:
                f.write(name)
            os.chmod(MF()["target"], 0o644)
        else:
            self.send(404, b"not found", "text/plain")
            return
        self.send(200, b'{"ok": true}', "application/json")


if __name__ == "__main__":
    threading.Thread(target=pad_poller, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"원격 모니터 실행 중: http://<Pi 주소>:{PORT}")
    server.serve_forever()
