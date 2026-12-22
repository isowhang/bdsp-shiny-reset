#!/usr/bin/env python3
"""기기 상태(온도·CPU·메모리·디스크) 읽기

- 홈서버: web_monitor.py 가 import 해서 /system 으로 보여 준다 (서버 자신 + 다른 기기 + 방 가습기)
- 라즈베리파이 등 다른 기기: 이 파일을 그대로 실행하면 포트 8092 에서 GET /sysinfo 로 같은 JSON을 준다
    python3 ~/sysinfo.py          (sudo 필요 없음, 읽기 전용, 집 내부망/Tailscale 전용)

파이썬 기본 기능만 쓴다.
"""
import glob
import json
import os
import shutil
import socket
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

CPU_SENSORS = ("coretemp", "k10temp", "cpu_thermal", "zenpower", "soc_thermal")
PORT = int(os.environ.get("SYSINFO_PORT", "8092"))


def _read(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def temperatures():
    """[{"label", "c"}] 와 대표 CPU 온도"""
    temps = []
    cpu_cands = []
    for hw in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        name = _read(f"{hw}/name", "")
        for inp in sorted(glob.glob(f"{hw}/temp*_input")):
            raw = _read(inp)
            if raw is None or not raw.lstrip("-").isdigit():
                continue
            c = int(raw) / 1000
            if c <= -40 or c >= 150:
                continue
            label = _read(inp.replace("_input", "_label"), "") or name
            temps.append({"label": f"{name} {label}".strip() if label != name else name, "c": round(c, 1)})
            if name in CPU_SENSORS:
                cpu_cands.append((("Package" in label or "Tctl" in label), c))
    if not temps:   # hwmon 이 없는 기기 (예전 커널의 파이 등)
        for tz in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
            raw = _read(f"{tz}/temp")
            if raw and raw.lstrip("-").isdigit():
                c = round(int(raw) / 1000, 1)
                temps.append({"label": _read(f"{tz}/type", "thermal"), "c": c})
    if cpu_cands:
        cpu = round(max(cpu_cands)[1], 1)       # 'Package' 값이 있으면 그것, 없으면 가장 높은 코어
    elif temps:
        cpu = max(t["c"] for t in temps)
    else:
        cpu = None
    return temps, cpu


_last_stat = {}


def cpu_percent():
    """직전 호출과의 /proc/stat 차이로 CPU 사용률 (첫 호출은 0.2초 재서 계산)"""
    def snap():
        parts = _read("/proc/stat", "").splitlines()[0].split()[1:]
        vals = list(map(int, parts))
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        return sum(vals), idle
    try:
        now = snap()
        prev = _last_stat.get("v")
        if prev is None or now[0] - prev[0] <= 0:
            time.sleep(0.2)
            prev, now = now, snap()
        _last_stat["v"] = now
        total, idle = now[0] - prev[0], now[1] - prev[1]
        return round(100 * (total - idle) / total, 1) if total > 0 else None
    except (IndexError, ValueError):
        return None


def memory():
    info = {}
    for line in (_read("/proc/meminfo", "") or "").splitlines():
        k, _, v = line.partition(":")
        info[k] = int(v.split()[0]) * 1024 if v.split() else 0
    total = info.get("MemTotal")
    avail = info.get("MemAvailable", info.get("MemFree"))
    if not total:
        return None
    return {"total": total, "used": total - avail, "percent": round(100 * (total - avail) / total, 1)}


def battery():
    for bat in glob.glob("/sys/class/power_supply/BAT*"):
        cap = _read(f"{bat}/capacity")
        if cap and cap.isdigit():
            return {"percent": int(cap), "status": _read(f"{bat}/status", "")}
    return None


def throttled():
    """라즈베리파이 전원 부족/과열 상태 (vcgencmd 없으면 None)"""
    if not shutil.which("vcgencmd"):
        return None
    try:
        out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True,
                             text=True, timeout=3).stdout.strip()
        v = int(out.split("=")[1], 16)
    except (OSError, subprocess.TimeoutExpired, IndexError, ValueError):
        return None
    now = []
    if v & 0x1: now.append("전압 부족")
    if v & 0x2: now.append("클럭 제한")
    if v & 0x4: now.append("속도 저하")
    if v & 0x8: now.append("온도 제한")
    past = v & 0xF0000
    return {"raw": hex(v), "now": now, "past": bool(past)}


def collect():
    temps, cpu_temp = temperatures()
    try:
        load = os.getloadavg()
    except OSError:
        load = None
    disk = shutil.disk_usage("/")
    up = _read("/proc/uptime", "0").split()[0]
    return {
        "ok": True,
        "host": socket.gethostname(),
        "cpu_temp": cpu_temp,
        "temps": temps,
        "cpu_percent": cpu_percent(),
        "cpus": os.cpu_count(),
        "load": [round(x, 2) for x in load] if load else None,
        "memory": memory(),
        "disk": {"total": disk.total, "used": disk.used,
                 "percent": round(100 * disk.used / disk.total, 1)},
        "uptime": int(float(up)),
        "battery": battery(),
        "throttled": throttled(),
        "time": int(time.time()),
    }


_cache = {"t": 0, "v": None}
_lock = threading.Lock()


def collect_cached(max_age=2.0):
    with _lock:
        if _cache["v"] is None or time.time() - _cache["t"] > max_age:
            _cache.update(t=time.time(), v=collect())
        return _cache["v"]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.split("?")[0] != "/sysinfo":
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps(collect_cached(), ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    print(f"기기 상태 서버: http://<이 기기>:{PORT}/sysinfo", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
