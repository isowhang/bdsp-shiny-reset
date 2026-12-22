"""파이어레드/리프그린 난수(RNG) 매크로 — 시드 도구(Ten Lines 정렬판)와 PicoDS 를 잇는다.

흐름 (blisy 의 FRLG 스타팅 튜토리얼과 같은 순서, 초판 DS GBA 슬롯 기준)
  1. DS 전원을 껐다 켜고(GPIO27), DS 메뉴가 뜨면 "GBA 시작" A 를 누른다 → 이 순간이 기준 0ms
  2. 시드 도구의 Seed Time(ms) 에 시드 버튼(A)을 누르고 세이브(이어하기) 화면까지 계속 누른다
  3. 이어하기 A → "지난 이야기" B 연타 → 몬스터볼 앞에서 A 몇 번 (예/아니요 직전까지)
  4. 시드 시점 + advances 프레임에 마지막 A (받기)
  시드 버튼·마지막 A 는 Pico 펌웨어가 화면 시작 신호(GSP)에 맞춰 누른다 (main.c 의 Q/G 명령).
  사이의 버튼(이어하기, B 연타)은 시간이 덜 중요해서 서버가 보낸다.

빗나가면 시드 도구 Calibration 탭에서 실제로 맞은 시드(ms)와 advance 를 찾아 넣는다 →
  보정값 = 보정값 + (목표 - 실제)   (EonTimer 의 Update 와 같은 규칙)
목표 시드·advance 를 정확히 맞혔는데 이로치가 아니면 지금 SID 후보를 지운다.

상태 파일: ~/frlg_rng.json
"""
import json
import os
import threading
import time

# ------------------------------------------------------------ 시간 (Ten Lines src/tenLines/index.ts 와 같은 값)
SYSTEM_TIMING = {
    "GBA": (16777216 / 280896, -260),
    "GBP": (16777216 / 280896, 200),
    "NDS": (16756991 / 280896, 788),     # DS GBA 슬롯: 클럭 16.757MHz → 59.6555fps
    "3DS": (16756991 / 280896, 1558),
    "Generic": (16777216 / 280896, 0),
}


def fps(console="NDS"):
    return SYSTEM_TIMING[console][0]


def frame_to_ms(frame, console="NDS"):
    """Ten Lines frameToMS: 기준(GBA 시작 버튼) 뒤 ms. frame 은 게임 시작 뒤 프레임"""
    rate, off = SYSTEM_TIMING[console]
    return int(frame / rate * 1000 // 1) + off


def frames_to_ms(frames, console="NDS"):
    """프레임 수 → 길이(ms, 소수)"""
    return frames / fps(console) * 1000


def ms_to_frames(ms, console="NDS"):
    return ms * fps(console) / 1000


# ------------------------------------------------------------ 3세대 난수 / SID 후보
def lcrng(seed):
    return (seed * 0x41C64E6D + 0x6073) & 0xFFFFFFFF


# blisy 튜토리얼: 901 advance 타이머(6번째 삐 소리)로 인트로 마지막 A → 이 advance 에서 SID 가 정해짐 (대사 속도 빠르게)
SID_ADVANCE_901 = {"ENG": 1150, "JPN": 1095, "ITA": 1137, "FRA": 1106, "GER": 1109, "SPA": 1103}


def sid_at(tid, advance):
    """FRLG: 이름을 정한 뒤 TID 로 난수를 다시 시작 → advance 번째 다음 값의 위 16비트가 SID"""
    s = tid & 0xFFFF
    for _ in range(advance + 1):
        s = lcrng(s)
    return s >> 16


def sid_candidates(tid, lang="JPN", spread=10):
    """가운데(가장 유력)부터 바깥쪽 순서: [(advance, sid), ...]"""
    center = SID_ADVANCE_901[lang]
    order = [center]
    for d in range(1, spread + 1):
        order += [center - d, center + d]
    return [(a, sid_at(tid, a)) for a in order]


# ------------------------------------------------------------ 시드 도구 값 → 계획
SEED_BUTTONS = {"a": "A", "start": "START", "select": "SELECT", "l": "L", "r": "R"}


def parse_settings(settings):
    """Ten Lines settings 문자열 'mono_a_a_none_none' → dict"""
    parts = (settings or "mono_a_a_none_none").split("_")
    parts += ["none"] * (5 - len(parts))
    sound, mode, button, held_mod, held = parts[:5]
    return {"sound": sound, "button_mode": mode, "seed_button": button,
            "held_modifier": held_mod, "held_button": held}


def make_plan(p):
    """시드 도구에서 보낸 값 → 계획 dict.
    p: game, console(NDS), tid, sid, initial_seed(16비트 정수 또는 hex), seed_time(1/16 프레임) 또는 seed_ms,
       advances, settings, label(선택), target_seed(선택)"""
    console = p.get("console") or "NDS"
    if console not in SYSTEM_TIMING:
        raise ValueError(f"모르는 게임기: {console}")
    if p.get("seed_time") is not None:
        seed_ms = frame_to_ms(float(p["seed_time"]) / 16, console)
    elif p.get("seed_ms") is not None:
        seed_ms = int(p["seed_ms"])
    else:
        raise ValueError("seed_time 이나 seed_ms 가 필요해요")
    adv = int(p["advances"])
    if adv <= 0:
        raise ValueError("advances 가 0 이하예요")
    st = parse_settings(p.get("settings"))
    if st["seed_button"] not in SEED_BUTTONS:
        raise ValueError(f"지원하지 않는 시드 버튼: {st['seed_button']}")
    if st["held_button"] != "none":
        raise ValueError("추가 버튼(Startup/Blackout)은 아직 지원하지 않아요. 시드 도구에서 '없음만'으로 고르세요")
    seed = p.get("initial_seed")
    if isinstance(seed, str):
        seed = int(seed, 16)
    return {
        "game": p.get("game", "lg_jpn"), "console": console,
        "tid": int(p.get("tid", 0)), "sid": int(p.get("sid", 0)),
        "initial_seed": seed, "seed_ms": seed_ms, "advances": adv,
        "settings": st, "label": p.get("label", ""),
        "target_seed": p.get("target_seed"), "received": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


# ------------------------------------------------------------ 버튼 순서
DEFAULT_ROUTE = {
    # 전원·DS 메뉴 (기준 전, 시간 덜 중요). 실기에서 맞출 것
    "power_press_ms": 300,         # 전원 스위치 누르는 길이
    "off_wait_ms": 2000,           # 끈 뒤 기다림
    "pre_anchor": [["A", 3500]],   # 켠 뒤 [버튼, 켠 뒤 ms]: 경고 화면 넘기기 등
    "menu_wait_ms": 6000,          # 켠 뒤 이 시간에 GBA 시작 버튼 = 기준 0
    "anchor_button": "A",
    # 시드 뒤 (기준 뒤 ms 가 아니라 앞 단계 뒤 ms)
    "seed_hold_ms": 2500,          # 시드 버튼을 세이브 화면까지 누르고 있는 시간
    "load_after_ms": 600,          # 뗀 뒤 이어하기 A
    "recap_b_ms": 7000,            # "지난 이야기" B 연타 시간
    "b_interval_ms": 250,
    "ball_a_presses": 3,           # 몬스터볼 앞 A (예/아니요 직전까지) — 실기에서 맞출 것
    "a_interval_ms": 700,
    "final_hold_ms": 80,
    "margin_ms": 1000,             # 마지막 A 전에 이만큼은 비어 있어야 함
    "after_final_ms": 3000,
}


def build_timeline(plan, cal, route):
    """기준(0) 뒤 ms 로 계산한 단계들.
    반환: (pico_steps, server_presses, t_final_ms)
      pico_steps: [(at_ms, [버튼], hold_ms, sync)]   — Pico 가 정확히 누름
      server_presses: [(at_ms, 버튼, hold_ms)]        — 서버가 보냄"""
    con = plan["console"]
    t_seed = plan["seed_ms"] + cal.get("seed_ms", 0)
    t_final = t_seed + frames_to_ms(plan["advances"] + cal.get("advances", 0), con)
    seed_btn = SEED_BUTTONS[plan["settings"]["seed_button"]]
    pico = [(0, [route["anchor_button"]], 80, False),
            (t_seed, [seed_btn], route["seed_hold_ms"], True),
            (t_final, ["A"], route["final_hold_ms"], True)]
    srv = []
    t = t_seed + route["seed_hold_ms"] + route["load_after_ms"]
    srv.append((t, "A", 80))
    end_b = t + 500 + route["recap_b_ms"]
    t += 500
    while t < end_b:
        srv.append((t, "B", 60))
        t += route["b_interval_ms"]
    for _ in range(route["ball_a_presses"]):
        t += route["a_interval_ms"]
        srv.append((t, "A", 80))
    if t + route["margin_ms"] > t_final:
        raise ValueError(f"advances 가 너무 적어요: 마지막 A({t_final / 1000:.1f}초) 전에 볼 앞까지 갈 시간이 없음 "
                         f"(필요 {(t + route['margin_ms']) / 1000:.1f}초). 시드 도구 최소 Advances 를 늘리세요")
    return pico, srv, t_final


# ------------------------------------------------------------ 상태 파일
def state_path(home=None):
    return os.path.join(home or os.path.expanduser("~"), "frlg_rng.json")


def load_state(home=None):
    try:
        with open(state_path(home)) as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {}
    s.setdefault("plan", None)
    s.setdefault("cal", {"seed_ms": 0, "advances": 0})
    s.setdefault("route", {})
    s.setdefault("sid", {"tid": None, "lang": "JPN", "candidates": [], "eliminated": [], "confirmed": None})
    s.setdefault("attempts", [])
    s.setdefault("status", "idle")
    return s


def save_state(s, home=None):
    p = state_path(home)
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def route_of(s):
    r = dict(DEFAULT_ROUTE)
    r.update(s.get("route") or {})
    return r


def set_sid_search(s, tid, lang="JPN", spread=10):
    s["sid"] = {"tid": int(tid), "lang": lang, "eliminated": [], "confirmed": None,
                "candidates": [{"advance": a, "sid": v} for a, v in sid_candidates(int(tid), lang, spread)]}
    return s


def next_sid(s):
    """아직 안 지운 후보 중 가장 유력한 것"""
    sd = s["sid"]
    if sd.get("confirmed") is not None:
        return sd["confirmed"]
    for c in sd.get("candidates", []):
        if c["sid"] not in sd.get("eliminated", []):
            return c["sid"]
    return None


def apply_result(s, r):
    """시도 결과 반영. r: shiny(bool, 선택), hit_seed_ms, hit_advances (시드 도구 Calibration 에서 찾은 실제 값)
    반환: 사람이 읽을 메시지"""
    plan = s.get("plan")
    if not plan:
        raise ValueError("계획이 없어요 (시드 도구에서 먼저 보내세요)")
    msgs = []
    att = s["attempts"][-1] if s["attempts"] else None
    if att is not None and att.get("result") is None:
        att["result"] = dict(r)
    if r.get("shiny"):
        s["sid"]["confirmed"] = plan.get("sid")
        s["status"] = "shiny"
        return f"이로치! SID {plan.get('sid')} 확정"
    hs, ha = r.get("hit_seed_ms"), r.get("hit_advances")
    if hs is not None and ha is not None:
        hs, ha = int(hs), int(ha)
        ds = plan["seed_ms"] - hs
        da = plan["advances"] - ha
        if ds == 0 and da == 0 and r.get("shiny") is False and plan.get("sid") is not None:
            sd = s["sid"]
            if plan["sid"] not in sd["eliminated"]:
                sd["eliminated"].append(plan["sid"])
            nxt = next_sid(s)
            s["status"] = "need_plan"
            msgs.append(f"목표를 정확히 맞혔는데 이로치가 아님 → SID {plan['sid']} 탈락. "
                        + (f"다음 후보 SID {nxt} 로 시드 도구에서 다시 찾아 보내세요" if nxt is not None
                           else "후보가 다 떨어졌어요 (범위를 넓히세요)"))
        else:
            s["cal"]["seed_ms"] += ds
            s["cal"]["advances"] += da
            msgs.append(f"보정: 시드 {ds:+d}ms, advance {da:+d} → 지금 보정값 시드 {s['cal']['seed_ms']:+d}ms, "
                        f"advance {s['cal']['advances']:+d}")
    return " / ".join(msgs) or "기록함"


# ------------------------------------------------------------ 실행 (PicoDS)
class Attempt:
    """한 번 시도. link 는 capture_pico.PicoLink (테스트에서는 가짜)"""

    def __init__(self, link, plan, cal, route, log=print, sleep=time.sleep, clock=time.monotonic):
        self.link, self.plan, self.cal, self.route = link, plan, cal, route
        self.log, self.sleep, self.clock = log, sleep, clock
        self.stop = threading.Event()

    def _mask(self, buttons):
        import capture_pico
        return capture_pico.button_mask(buttons)

    def _press(self, button, ms):
        self.link.send(f"P {self._mask([button]):x} {int(ms)}")

    def _wait_until(self, t0, ms):
        while True:
            if self.stop.is_set():
                raise InterruptedError("멈춤")
            left = t0 + ms / 1000 - self.clock()
            if left <= 0:
                return
            self.sleep(min(left, 0.05))

    def ds_is_on(self):
        a = self.link.ask("I", "picods")
        self.sleep(0.15)
        b = self.link.ask("I", "picods")
        f = []
        for t in (a, b):
            for tok in (t or "").split():
                if tok.startswith("frames="):
                    f.append(int(tok[7:]))
        return len(f) == 2 and f[1] != f[0]

    def run(self):
        r, plan = self.route, self.plan
        pico, srv, t_final = build_timeline(plan, self.cal, r)
        res = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "seed_ms": plan["seed_ms"],
               "advances": plan["advances"], "sid": plan.get("sid"), "cal": dict(self.cal),
               "t_seed_ms": round(pico[1][0], 1), "t_final_ms": round(t_final, 1), "steps": [], "result": None}
        # 1. 전원 껐다 켜기
        if self.ds_is_on():
            self.log("DS 끄는 중")
            self._press("POWER", r["power_press_ms"])
            self.sleep((r["power_press_ms"] + r["off_wait_ms"]) / 1000)
        self.log("DS 켜는 중")
        self._press("POWER", r["power_press_ms"])
        t_on = self.clock()
        for b, at in r["pre_anchor"]:
            self._wait_until(t_on, at)
            self._press(b, 100)
        # 2. 스크립트 올리기 (기준 전에)
        self.link.ask("A", "ok abort")
        self.link.ask("Q", "ok clear")
        for at, bs, hold, sync in pico:
            line = f"Q {int(round(at * 1000))} {self._mask(bs):x} {int(hold)}" + (" v" if sync else "")
            if not (self.link.ask(line, "ok step") or "").startswith("ok step"):
                raise RuntimeError(f"Pico 가 단계를 안 받음: {line}")
        self._wait_until(t_on, r["menu_wait_ms"])
        # 3. 기준 0 = GBA 시작 버튼 (Pico 가 G 받는 순간 0ms 단계로 누름)
        go = self.link.ask("G", "go")
        if not go:
            raise RuntimeError("Pico 가 G 에 답이 없음")
        t0 = self.clock()
        self.log(f"GBA 시작 (시드 {pico[1][0] / 1000:.3f}초, 마지막 A {t_final / 1000:.3f}초)")
        for at, b, hold in srv:
            self._wait_until(t0, at)
            self._press(b, hold)
        self._wait_until(t0, t_final + r["after_final_ms"])
        for t in self.link.pop_texts("step") if hasattr(self.link, "pop_texts") else []:
            res["steps"].append(t)
        return res


_run_lock = threading.Lock()


def run_attempt(home=None, link=None, log=print):
    """상태 파일의 계획으로 한 번 시도하고 기록 (웹에서 부름)"""
    if not _run_lock.acquire(blocking=False):
        raise RuntimeError("이미 시도 중이에요")
    try:
        s = load_state(home)
        if not s.get("plan"):
            raise ValueError("계획이 없어요 (시드 도구에서 먼저 보내세요)")
        if link is None:
            import capture_pico
            link = capture_pico.PicoLink.get()
            if link.fd is None:
                link.open()
        s["status"] = "running"
        save_state(s, home)
        try:
            res = Attempt(link, s["plan"], s["cal"], route_of(s), log=log).run()
        except Exception as e:
            s = load_state(home)
            s["status"] = f"error: {e}"
            save_state(s, home)
            raise
        s = load_state(home)
        s["attempts"] = (s["attempts"] + [res])[-50:]
        s["status"] = "await_result"     # 시드 도구 Calibration 으로 실제 값 넣기 기다림
        save_state(s, home)
        return res
    finally:
        _run_lock.release()
