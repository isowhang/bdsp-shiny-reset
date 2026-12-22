#!/usr/bin/env python3
"""리프그린 RNG 매크로(frlg_rng.py, frlg_web.py) 오프라인 검증 — PicoDS 없이 실행
실행:  python3 tests/test_frlg.py"""
import json
import os
import sys
import tempfile
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import frlg_rng as fr  # noqa: E402
import frlg_web  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))


# ---- 시간 계산 = Ten Lines frameToMS
check("NDS fps 59.6555", abs(fr.fps("NDS") - 59.6555) < 1e-3, fr.fps("NDS"))
check("frame_to_ms NDS 0 = 788", fr.frame_to_ms(0, "NDS") == 788)
# Ten Lines: Math.floor(frame / rate * 1000) + offset
check("frame_to_ms NDS 1000", fr.frame_to_ms(1000, "NDS") == int(1000 / (16756991 / 280896) * 1000) + 788)
check("frame_to_ms GBA 60", fr.frame_to_ms(60, "GBA") == int(60 / (16777216 / 280896) * 1000) - 260)

# ---- SID (retailrng.com 튜토리얼 예시: TID 13789 → 1148번째 42915, 1150번째 53782)
check("SID 예시 1150", fr.sid_at(13789, 1150) == 53782)
check("SID 예시 1148", fr.sid_at(13789, 1148) == 42915)
check("기존 SID 53367 = 영어판 1150", fr.sid_at(5949, 1150) == 53367)
c = fr.sid_candidates(5949, "JPN", 2)
check("일본판 후보 가운데 1095", c[0] == (1095, 65135), c[:3])
check("후보 순서 가운데→바깥", [a for a, _ in c] == [1095, 1094, 1096, 1093, 1097])

# ---- 계획
plan = fr.make_plan({"game": "lg_jpn", "console": "NDS", "tid": 5949, "sid": 65135,
                     "initial_seed": "01AD", "seed_time": 16 * 1800, "advances": 2000,
                     "settings": "mono_a_a_none_none"})
check("계획 시드 ms", plan["seed_ms"] == fr.frame_to_ms(1800, "NDS"), plan["seed_ms"])
check("계획 초기 시드 hex", plan["initial_seed"] == 0x01AD)
try:
    fr.make_plan({"seed_ms": 1000, "advances": 2000, "settings": "mono_a_a_startup_a"})
    check("Startup 버튼은 아직 거절", False)
except ValueError:
    check("Startup 버튼은 아직 거절", True)

route = dict(fr.DEFAULT_ROUTE)
pico, srv, t_final = fr.build_timeline(plan, {"seed_ms": 0, "advances": 0}, route)
check("Pico 단계 3개 (기준 A, 시드 A, 마지막 A)", len(pico) == 3 and pico[0][0] == 0)
check("시드 A 는 세이브 화면까지 누름", pico[1][1] == ["A"] and pico[1][2] == route["seed_hold_ms"] and pico[1][3])
exp_final = plan["seed_ms"] + 2000 / fr.fps("NDS") * 1000
check("마지막 A = 시드 + advances 프레임", abs(t_final - exp_final) < 1e-6, (t_final, exp_final))
check("서버 버튼은 시드 뒤, 마지막 A 전", all(plan["seed_ms"] < t < t_final - 999 for t, _, _ in srv))
pico2, _, t2 = fr.build_timeline(plan, {"seed_ms": -30, "advances": 3}, route)
check("보정 반영", abs(pico2[1][0] - (plan["seed_ms"] - 30)) < 1e-9
      and abs(t2 - (plan["seed_ms"] - 30 + 2003 / fr.fps("NDS") * 1000)) < 1e-6)
try:
    fr.build_timeline(dict(plan, advances=100), {}, route)
    check("advances 너무 적으면 거절", False)
except ValueError:
    check("advances 너무 적으면 거절", True)

# ---- 결과 반영
with tempfile.TemporaryDirectory() as home:
    s = fr.load_state(home)
    s["plan"] = plan
    fr.set_sid_search(s, 5949, "JPN", 3)
    msg = fr.apply_result(s, {"hit_seed_ms": plan["seed_ms"] + 20, "hit_advances": 1997, "shiny": False})
    check("빗나감 → 보정 (목표-실제)", s["cal"] == {"seed_ms": -20, "advances": 3}, (s["cal"], msg))
    check("빗나감이면 SID 안 지움", s["sid"]["eliminated"] == [])
    fr.apply_result(s, {"hit_seed_ms": plan["seed_ms"], "hit_advances": 2000, "shiny": False})
    check("정확히 맞혔는데 이로치 아님 → SID 탈락", s["sid"]["eliminated"] == [65135] and fr.next_sid(s) == 61009,
          s["sid"])
    check("탈락 뒤 새 계획 필요", s["status"] == "need_plan")
    s["plan"] = dict(plan, sid=61009)
    fr.apply_result(s, {"shiny": True})
    check("이로치 → SID 확정", s["sid"]["confirmed"] == 61009 and fr.next_sid(s) == 61009)
    fr.save_state(s, home)
    check("저장·불러오기", fr.load_state(home)["sid"]["confirmed"] == 61009)


# ---- 시도 (가짜 Pico, 가짜 시계)
class FakeLink:
    def __init__(self):
        self.sent = []
        self.frames = 100
        self.on = True

    def send(self, line):
        self.sent.append((clock.t, line))
        if line.startswith("P 1000"):
            self.on = not self.on

    def ask(self, line, prefix="", timeout=1.0):
        self.send(line)
        if line == "I":
            if self.on:
                self.frames += 9
            return f"picods v2 frames={self.frames}"
        if line == "G":
            return "go n=3"
        if line.startswith("Q "):
            return "ok step"
        if line == "Q":
            return "ok clear"
        if line == "A":
            return "ok abort"
        return None

    def pop_texts(self, prefix=""):
        return ["step 0 t=10 f=0 late=10 sync=0"]


class Clock:
    t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, d):
        self.t += d


clock = Clock()
link = FakeLink()
att = fr.Attempt(link, plan, {"seed_ms": 0, "advances": 0}, route, log=lambda m: None,
                 sleep=clock.sleep, clock=clock)
res = att.run()
lines = [l for _, l in link.sent]
pw = [i for i, l in enumerate(lines) if l.startswith("P 1000 ")]
check("켜져 있으면 끄고 다시 켬 (전원 2번)", len(pw) == 2, lines[:6])
qs = [l for l in lines if l.startswith("Q ")]
check("Pico 에 3단계", len(qs) == 3, qs)
check("시드 단계 us·마스크·누름·v", qs[1] == f"Q {plan['seed_ms'] * 1000} 1 {route['seed_hold_ms']} v", qs[1])
check("마지막 단계 us", qs[2] == f"Q {int(round(t_final * 1000))} 1 80 v", qs[2])
g = lines.index("G")
check("G 는 스크립트 다음", g > lines.index(qs[-1]))
t_go = [t for t, l in link.sent if l == "G"][0]
t_on = [t for t, l in link.sent if l.startswith("P 1000")][1]
check("켠 뒤 menu_wait 에 기준", abs((t_go - t_on) - route["menu_wait_ms"] / 1000) < 0.06, t_go - t_on)
after = [(t - t_go, l) for t, l in link.sent if t >= t_go and l.startswith("P ")]
check("서버 버튼 시각 맞음", all(abs(dt * 1000 - at) < 60 for (dt, _), (at, _, _) in zip(after, srv)),
      after[:3])
check("시도 기록", res["t_final_ms"] == round(t_final, 1) and bool(res["steps"]))


# ---- 웹 API
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_OPTIONS(self):
        frlg_web.options(self)

    def do_GET(self):
        if not frlg_web.handle_get(self, self.path, H.home):
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if not frlg_web.handle_post(self, self.path, H.home):
            self.send_response(404)
            self.end_headers()


with tempfile.TemporaryDirectory() as home:
    H.home = home
    srvr = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srvr.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srvr.server_address[1]}"

    def post(p, b):
        req = urllib.request.Request(base + p, json.dumps(b).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read()), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read()), dict(e.headers)

    code, j, hd = post("/frlg/plan", {"console": "NDS", "tid": 5949, "sid": 65135, "initial_seed": "01AD",
                                      "seed_time": 16 * 1800, "advances": 2000, "settings": "mono_a_a_none_none"})
    check("웹: 계획 받기", code == 200 and j["ok"], j)
    check("웹: CORS 헤더", hd.get("Access-Control-Allow-Origin") == "*")
    with urllib.request.urlopen(base + "/frlg/state") as r:
        st = json.loads(r.read())
    check("웹: 상태에 SID 후보 자동", st["next_sid"] == 65135 and st["timeline"]["seed_ms"] == plan["seed_ms"], st)
    code, j, _ = post("/frlg/result", {"hit_seed_ms": plan["seed_ms"] - 10, "hit_advances": 2002})
    check("웹: 보정 반영", code == 200 and fr.load_state(home)["cal"] == {"seed_ms": 10, "advances": -2}, j)
    code, j, _ = post("/frlg/route", {"nope": 1})
    check("웹: 모르는 설정 거절", code == 400)
    code, j, _ = post("/frlg/route", {"ball_a_presses": 4})
    check("웹: 설정 바꾸기", code == 200 and fr.route_of(fr.load_state(home))["ball_a_presses"] == 4)
    req = urllib.request.Request(base + "/frlg/plan", method="OPTIONS")
    with urllib.request.urlopen(req) as r:
        check("웹: OPTIONS", r.status == 204 and r.headers.get("Access-Control-Allow-Private-Network") == "true")
    with urllib.request.urlopen(base + "/frlg") as r:
        page = r.read().decode()
        check("웹: 화면에 목표 설정", "RNG" in page and "p_seed" in page and "saveRoute" in page)
    code, j, _ = post("/frlg/plan", {"console": "NDS", "game": "lg_jpn", "tid": 5949, "sid": 65135,
                                     "seed_ms": "2500", "advances": "2000", "settings": "mono_a_a_none_none"})
    check("웹: 화면 형식(seed_ms 문자열)으로 목표 저장", code == 200 and fr.load_state(home)["plan"]["seed_ms"] == 2500, j)
    srvr.shutdown()

print(f"\n{sum(results)}/{len(results)} PASS")
sys.exit(0 if all(results) else 1)
