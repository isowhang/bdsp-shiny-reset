#!/usr/bin/env python3
"""방 가습기(샤오미 Smartmi 가습기 3, zhimi.humidifier.ca6) 제어 API

안드로이드 앱이 홈서버의 이 서버에 요청하면, 서버가 같은 와이파이의 가습기에
miIO(MIoT) 명령을 보낸다. python-miio 버전에 따라 클래스 이름이 달라서
속성 번호(siid/piid)로 직접 읽고 쓴다.

  GET  /                   휴대폰·PC 브라우저용 제어 화면 (이로치 화면 :8080 과 탭으로 오감)
  GET  /humidifier          {"ok": true, "power": true, "humidity": 45, ...}
  POST /humidifier  {"power": true, "mode": "auto", "target_humidity": 50,
                     "led": 2, "buzzer": false, "child_lock": false}  (필요한 것만)

설정: ~/humidifier.json  {"ip": "192.168.0.41", "token": "..."}  (chmod 600, 커밋 금지)
실행: ~/miio/bin/python ~/bdsp/humidifier_api.py   (python-miio 가 있는 venv)
포트 8081, 집 내부망/Tailscale 전용 (포트 포워딩 금지).
"""
import json
import os
import threading
import time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

from miio import Device
from miio.exceptions import DeviceException

PORT = int(os.environ.get("HUMIDIFIER_PORT", "8081"))
CONFIG_FILE = os.path.expanduser("~/humidifier.json")

# https://miot-spec.org/miot-spec-v2/instance?type=urn:miot-spec-v2:device:humidifier:0000A00E:zhimi-ca6:1
PROPS = {
    "power":           (2, 1),   # bool
    "fault":           (2, 2),   # 0 = 정상
    "mode":            (2, 5),   # 0 수동(Fav), 1 자동, 2 수면
    "target_humidity": (2, 6),   # 30~60
    "water_level":     (2, 7),   # 0 부족, 1 보통, 2 가득
    "dry":             (2, 8),   # 끌 때 자동 건조
    "status":          (2, 9),   # 1 꺼짐, 2 가습 중, 3 건조 중, 4 세척 중
    "temperature":     (3, 7),
    "humidity":        (3, 9),
    "buzzer":          (4, 1),
    "led":             (5, 2),   # 0 끔, 1 어둡게, 2 밝게
    "child_lock":      (6, 1),
    "fan_speed":       (7, 1),   # 실제 팬 속도 rpm
}
MODES = {"manual": 0, "auto": 1, "sleep": 2}
MODE_NAMES = {v: k for k, v in MODES.items()}
STATUS_NAMES = {1: "off", 2: "working", 3: "drying", 4: "cleaning"}
WRITABLE = {"power", "mode", "target_humidity", "dry", "buzzer", "led", "child_lock"}

lock = threading.Lock()     # 가습기에는 한 번에 한 요청만
dev = None
cache = {"time": 0, "data": None}


def device():
    global dev
    if dev is None:
        with open(CONFIG_FILE) as f:
            cfg = json.load(f)
        dev = Device(cfg["ip"], cfg["token"], timeout=3)
    return dev


def call(method, params):
    """실패하면 연결을 새로 만들어 한 번 더 (가습기 재부팅 후 세션이 꼬이는 경우)"""
    global dev
    try:
        return device().send(method, params)
    except DeviceException:
        dev = None
        return device().send(method, params)


def read_status():
    req = [{"did": name, "siid": s, "piid": p} for name, (s, p) in PROPS.items()]
    res = call("get_properties", req)
    data = {r["did"]: r.get("value") for r in res if r.get("code") == 0}
    data["mode"] = MODE_NAMES.get(data.get("mode"), data.get("mode"))
    data["status"] = STATUS_NAMES.get(data.get("status"), data.get("status"))
    data["ok"] = True
    data["time"] = int(time.time())
    return data


def get_status(max_age=2.0):
    """앱 여러 개가 동시에 새로고침해도 가습기에는 2초에 한 번만 묻는다"""
    with lock:
        if cache["data"] and time.time() - cache["time"] < max_age:
            return cache["data"]
        data = read_status()
        cache.update(time=time.time(), data=data)
        return data


def set_values(body):
    req = []
    for name, value in body.items():
        if name not in WRITABLE:
            raise ValueError(f"바꿀 수 없는 항목: {name}")
        if name == "mode":
            if value not in MODES:
                raise ValueError("mode 는 manual / auto / sleep")
            value = MODES[value]
        elif name == "target_humidity":
            value = int(value)
            if not 30 <= value <= 60:
                raise ValueError("목표 습도는 30~60%")
        elif name == "led":
            value = int(value)
            if value not in (0, 1, 2):
                raise ValueError("led 는 0~2")
        else:
            value = bool(value)
        s, p = PROPS[name]
        req.append({"did": name, "siid": s, "piid": p, "value": value})
    if not req:
        return
    with lock:
        res = call("set_properties", req)
        cache["data"] = None
    bad = [r["did"] for r in res if r.get("code") != 0]
    if bad:
        raise DeviceException(f"가습기가 거부함: {', '.join(bad)}")


# ---------------------------------------------------------------- 웹 페이지
PAGE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>가습기</title>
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
  h1 { font-size: 22px; margin: 4px 0 12px; }
  .card { background: #1b1b1b; border-radius: 12px; padding: 16px;
          display: flex; justify-content: space-around; text-align: center; }
  .card b { display: block; font-size: 34px; }
  .card span { color: #999; font-size: 13px; }
  .msg { margin: 10px 0; color: #aaa; }
  .warn { color: #ff9800; }
  .err { color: #ff5252; }
  .row { display: flex; align-items: center; justify-content: space-between;
         margin-top: 16px; font-size: 17px; }
  .label { color: #999; margin-top: 18px; margin-bottom: 8px; }
  .seg { display: flex; gap: 6px; }
  .seg button { flex: 1; padding: 12px 0; border: 1px solid #444; border-radius: 10px;
                background: #111; color: #ddd; font-size: 16px; }
  .seg button.on { background: #2e7d32; border-color: #2e7d32; color: #fff; font-weight: 700; }
  .power { width: 100%; padding: 18px 0; border: 0; border-radius: 12px; font-size: 20px;
           font-weight: 700; color: #fff; margin-top: 14px; }
  input[type=range] { width: 100%; }
  input[type=checkbox] { width: 24px; height: 24px; }
  button:disabled, input:disabled { opacity: .5; }
</style>
</head>
<body>
<div class="wrap">
  <div class="nav"><a id="navMacro" href="#">✨ 이로치</a><a class="on" href="/">💧 가습기</a><a id="navDev" href="#">🌡️ 기기</a></div>
  <h1>의서방 가습기</h1>
  <div class="card">
    <div><b id="hum">-</b><span>현재 습도</span></div>
    <div><b id="temp">-</b><span>온도</span></div>
    <div><b id="water">-</b><span>물</span></div>
  </div>
  <div class="msg" id="msg">불러오는 중...</div>

  <button class="power" id="power">-</button>

  <div class="label">모드</div>
  <div class="seg" id="mode">
    <button data-v="auto">자동</button><button data-v="sleep">수면</button><button data-v="manual">수동</button>
  </div>

  <div class="label">목표 습도 <b id="targetVal">-</b></div>
  <input type="range" id="target" min="30" max="60" step="1">

  <div class="label">화면 밝기</div>
  <div class="seg" id="led">
    <button data-v="0">끄기</button><button data-v="1">어둡게</button><button data-v="2">밝게</button>
  </div>

  <div class="row">버튼 소리 <input type="checkbox" id="buzzer"></div>
  <div class="row">끌 때 자동 건조 <input type="checkbox" id="dry"></div>
  <div class="row">잠금 (본체 버튼) <input type="checkbox" id="child_lock"></div>
</div>
<script>
const $ = id => document.getElementById(id);
$("navMacro").href = location.protocol + "//" + location.hostname + ":8080/";
$("navDev").href = location.protocol + "//" + location.hostname + ":8080/devices";
const STATUS = {working: "가습 중", drying: "건조 중", cleaning: "세척 중", off: "꺼짐"};
const WATER = {0: "부족", 1: "보통", 2: "가득"};
let st = null, busy = false, dragging = false;

function render(s) {
  st = s;
  $("hum").textContent = s.humidity != null ? s.humidity + "%" : "-";
  $("temp").textContent = s.temperature != null ? s.temperature.toFixed(1) + "°" : "-";
  $("water").textContent = WATER[s.water_level] || "-";
  $("water").className = s.water_level === 0 ? "warn" : "";
  let m = "상태: " + (STATUS[s.status] || s.status);
  if (s.fault) m += " · 오류 코드 " + s.fault;
  if (s.water_level === 0) m += " · 물을 채워 주세요";
  $("msg").textContent = m;
  $("msg").className = "msg" + (s.fault || s.water_level === 0 ? " warn" : "");
  $("power").textContent = s.power ? "전원 끄기" : "전원 켜기";
  $("power").style.background = s.power ? "#c62828" : "#2e7d32";
  for (const b of $("mode").children) b.classList.toggle("on", b.dataset.v === s.mode);
  for (const b of $("led").children) b.classList.toggle("on", +b.dataset.v === s.led);
  if (!dragging) { $("target").value = s.target_humidity; $("targetVal").textContent = s.target_humidity + "%"; }
  for (const k of ["buzzer", "dry", "child_lock"]) $(k).checked = !!s[k];
}

function setBusy(b) {
  busy = b;
  for (const el of document.querySelectorAll("button, input")) el.disabled = b;
}

async function refresh() {
  if (busy) return;
  try {
    const r = await fetch("/humidifier", {cache: "no-store"});
    const s = await r.json();
    if (!s.ok) throw new Error(s.error);
    render(s);
  } catch (e) {
    $("msg").textContent = "가습기 상태를 못 읽었어요: " + e.message;
    $("msg").className = "msg err";
  }
}

async function set(obj) {
  setBusy(true);
  try {
    const r = await fetch("/humidifier", {method: "POST", body: JSON.stringify(obj)});
    const s = await r.json();
    if (!s.ok) throw new Error(s.error);
    render(s);
  } catch (e) {
    $("msg").textContent = "제어 실패: " + e.message;
    $("msg").className = "msg err";
  } finally {
    setBusy(false);
  }
}

$("power").onclick = () => st && set({power: !st.power});
for (const b of $("mode").children) b.onclick = () => set({mode: b.dataset.v});
for (const b of $("led").children) b.onclick = () => set({led: +b.dataset.v});
$("target").oninput = () => { dragging = true; $("targetVal").textContent = $("target").value + "%"; };
$("target").onchange = () => { dragging = false; set({target_humidity: +$("target").value}); };
for (const k of ["buzzer", "dry", "child_lock"]) $(k).onchange = () => set({[k]: $(k).checked});

refresh();
setInterval(refresh, 5000);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.split("?")[0] == "/":
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.split("?")[0] != "/humidifier":
            return self.reply(404, {"ok": False, "error": "not found"})
        try:
            self.reply(200, get_status())
        except FileNotFoundError:
            self.reply(500, {"ok": False, "error": f"{CONFIG_FILE} 가 없어요"})
        except Exception as e:
            self.reply(502, {"ok": False, "error": f"가습기 응답 없음: {e}"})

    def do_POST(self):
        if self.path.split("?")[0] != "/humidifier":
            return self.reply(404, {"ok": False, "error": "not found"})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(n) or b"{}")
            set_values(body)
            self.reply(200, get_status(max_age=0))
        except (ValueError, TypeError) as e:
            self.reply(400, {"ok": False, "error": str(e)})
        except Exception as e:
            self.reply(502, {"ok": False, "error": f"가습기 제어 실패: {e}"})


# ---------------------------------------------------------------- 물 부족 알림
NTFY_FILE = os.path.expanduser("~/bdsp_ntfy_topic.txt")      # 이로치 매크로와 같은 ntfy 주제
WATER_ALERTED = os.path.expanduser("~/humidifier_water_alerted")  # 있으면 이미 알림 보냄 (물을 채우면 지움)
WATER_POLL_SEC = 1800     # 30분마다


def ntfy(title, message, priority="high", tags="droplet"):
    import urllib.parse
    import urllib.request
    try:
        with open(NTFY_FILE) as f:
            topic = f.read().strip()
    except FileNotFoundError:
        return False
    if not topic:
        return False
    url = f"https://ntfy.sh/{topic}?" + urllib.parse.urlencode(
        {"title": title, "priority": priority, "tags": tags})
    try:
        urllib.request.urlopen(urllib.request.Request(url, data=message.encode("utf-8"), method="POST"),
                               timeout=15).close()
        return True
    except OSError as e:
        print(f"알림 전송 실패: {e}", flush=True)
        return False


def water_watch():
    """30분마다 물통 수위(0 부족 / 1 보통 / 2 가득)를 보고, 부족이 되면 한 번 알림.
    물을 채워 수위가 1 이상이면 다시 알릴 준비"""
    ok_count = 0
    while True:
        try:
            level = get_status(max_age=30).get("water_level")
        except Exception:
            level = None
        if level == 0:
            ok_count = 0
            if not os.path.exists(WATER_ALERTED):
                if ntfy("가습기 물 부족", "가습기 물통이 비었어요. 물을 채워 주세요."):
                    open(WATER_ALERTED, "w").close()
                    print("물 부족 알림 보냄", flush=True)
        elif level in (1, 2):
            ok_count += 1
            if ok_count >= 1 and os.path.exists(WATER_ALERTED):
                os.remove(WATER_ALERTED)
                print("물 채움 확인. 다음에 부족하면 다시 알림", flush=True)
        time.sleep(WATER_POLL_SEC)


if __name__ == "__main__":
    threading.Thread(target=water_watch, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"가습기 API 실행 중: http://homeserver:{PORT}/humidifier", flush=True)
    server.serve_forever()
