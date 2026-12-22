"""웹 모니터(web_monitor.py)의 /frlg 경로: 리프그린 RNG 매크로 화면과 시드 도구 연동 API.

  GET  /frlg              화면 (계획·보정·SID 후보·시도 기록)
  GET  /frlg/state        상태 JSON
  POST /frlg/plan         목표 저장 (/frlg 화면의 목표 설정, JSON 은 frlg_rng.make_plan 참고)
  POST /frlg/result       시드 도구 "보정 반영" / 화면의 결과 입력 {hit_seed_ms, hit_advances, shiny}
  POST /frlg/sid          SID 후보 만들기 {tid, lang}
  POST /frlg/attempt      한 번 시도 (백그라운드)
  POST /frlg/route        버튼 순서 설정 일부 바꾸기 (JSON)
  POST /frlg/cal          보정값 직접 설정 {seed_ms, advances}
시드 도구는 노트북(localhost:5179)에서도 열기 때문에 CORS 를 허용한다 (집 안 네트워크 전용 서버).
"""
import json
import threading

import frlg_rng

_log = []


def _logline(msg):
    _log.append(msg)
    del _log[:-30]


def state_json(home):
    s = frlg_rng.load_state(home)
    out = dict(s)
    out["route"] = frlg_rng.route_of(s)
    out["next_sid"] = frlg_rng.next_sid(s)
    out["log"] = list(_log)
    if s.get("plan"):
        try:
            pico, srv, t_final = frlg_rng.build_timeline(s["plan"], s["cal"], out["route"])
            out["timeline"] = {"seed_ms": round(pico[1][0], 1), "final_ms": round(t_final, 1),
                               "server_presses": len(srv)}
        except ValueError as e:
            out["timeline"] = {"error": str(e)}
    return out


def cors(h):
    h.send_header("Access-Control-Allow-Origin", "*")
    h.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    h.send_header("Access-Control-Allow-Headers", "Content-Type")
    # 크롬: 공개/로컬 페이지 → 사설 IP 요청 허용
    h.send_header("Access-Control-Allow-Private-Network", "true")


def reply(h, code, obj):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    h.send_response(code)
    cors(h)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    h.wfile.write(body)


def options(h):
    h.send_response(204)
    cors(h)
    h.send_header("Content-Length", "0")
    h.end_headers()


def _body(h):
    n = int(h.headers.get("Content-Length") or 0)
    if n > 65536:
        raise ValueError("너무 큼")
    raw = h.rfile.read(n) if n else b""
    return json.loads(raw.decode("utf-8")) if raw else {}


def handle_get(h, path, home):
    if path == "/frlg":
        body = PAGE.encode("utf-8")
        h.send_response(200)
        h.send_header("Content-Type", "text/html; charset=utf-8")
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)
        return True
    if path == "/frlg/state":
        reply(h, 200, state_json(home))
        return True
    return False


def handle_post(h, path, home):
    if not path.startswith("/frlg/"):
        return False
    try:
        data = _body(h)
        s = frlg_rng.load_state(home)
        msg = "ok"
        if path == "/frlg/plan":
            if s.get("status") == "running":
                raise RuntimeError("시도 중에는 바꿀 수 없어요")
            s["plan"] = frlg_rng.make_plan(data)
            sd = s["sid"]
            if s["plan"]["tid"] and sd.get("tid") != s["plan"]["tid"]:
                frlg_rng.set_sid_search(s, s["plan"]["tid"], sd.get("lang") or "JPN")
            s["status"] = "ready"
            p = s["plan"]
            msg = f"받음: 시드 {p['seed_ms']}ms, advances {p['advances']}, SID {p['sid']}"
        elif path == "/frlg/result":
            msg = frlg_rng.apply_result(s, data)
            if s["status"] not in ("shiny", "need_plan"):
                s["status"] = "ready"
        elif path == "/frlg/sid":
            frlg_rng.set_sid_search(s, int(data["tid"]), data.get("lang", "JPN"), int(data.get("spread", 10)))
            msg = f"SID 후보 {len(s['sid']['candidates'])}개, 가장 유력 {frlg_rng.next_sid(s)}"
        elif path == "/frlg/route":
            r = dict(s.get("route") or {})
            for k, v in data.items():
                if k not in frlg_rng.DEFAULT_ROUTE:
                    raise ValueError(f"모르는 설정: {k}")
                r[k] = v
            s["route"] = r
        elif path == "/frlg/cal":
            s["cal"] = {"seed_ms": int(data.get("seed_ms", 0)), "advances": int(data.get("advances", 0))}
        elif path == "/frlg/attempt":
            def go():
                try:
                    res = frlg_rng.run_attempt(home, log=_logline)
                    _logline(f"시도 끝 (마지막 A {res['t_final_ms'] / 1000:.3f}초). 결과를 넣어 주세요")
                except Exception as e:      # noqa: BLE001 — 화면에 그대로 보여 줌
                    _logline(f"시도 실패: {e}")
            threading.Thread(target=go, daemon=True).start()
            reply(h, 200, {"ok": True, "msg": "시도 시작"})
            return True
        else:
            reply(h, 404, {"ok": False, "error": "not found"})
            return True
        frlg_rng.save_state(s, home)
        _logline(msg)
        reply(h, 200, {"ok": True, "msg": msg})
    except (ValueError, KeyError, TypeError, RuntimeError) as e:
        reply(h, 400, {"ok": False, "error": str(e)})
    return True


PAGE = r"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>리프그린 RNG</title>
<style>
body{font-family:system-ui,sans-serif;background:#111;color:#eee;margin:0;padding:12px;max-width:720px}
h1{font-size:20px}h2{font-size:16px;margin:18px 0 6px;color:#9cf}
.box{background:#1c1c1c;border-radius:8px;padding:10px;margin-bottom:10px}
td{padding:2px 8px}input{width:90px;background:#222;color:#eee;border:1px solid #444;padding:4px}
button{background:#2a6;color:#fff;border:0;border-radius:6px;padding:8px 12px;margin:4px 4px 0 0}
button.gray{background:#444}.x{text-decoration:line-through;color:#777}.ok{color:#6e6}
pre{white-space:pre-wrap;font-size:12px;color:#aaa}
</style></head><body>
<h1>리프그린 RNG (DS GBA 슬롯)</h1>
<div class="box" id="plan"></div>
<button onclick="post('/frlg/attempt')">한 번 시도</button>
<a href="/tenlines/?page=1" style="color:#9cf;margin-left:8px">시드 도구 열기</a>
<h2>목표 설정 (시드 도구 표의 값을 그대로)</h2>
<div class="box"><table>
<tr><td>이름</td><td><input id="p_label" style="width:160px" placeholder="이상해씨 이로치"></td></tr>
<tr><td>TID</td><td><input id="p_tid"> <button class="gray" onclick="mkSid()">SID 후보 만들기</button></td></tr>
<tr><td>SID</td><td><input id="p_sid"> <select id="p_sidsel" onchange="p_sid.value=this.value"></select></td></tr>
<tr><td>Seed Time (ms)</td><td><input id="p_seed"></td></tr>
<tr><td>초기 시드 (hex)</td><td><input id="p_iseed" placeholder="01AD"></td></tr>
<tr><td>Advances</td><td><input id="p_adv"></td></tr>
<tr><td>시드 버튼</td><td><select id="p_btn"><option value="a">A</option><option value="start">Start</option>
<option value="l">L</option><option value="r">R</option><option value="select">Select</option></select>
 소리 <select id="p_sound"><option>mono</option><option>stereo</option></select>
 버튼 모드 <select id="p_mode"><option value="a">L=A</option><option value="h">Help</option><option value="r">LR</option></select></td></tr>
</table><button onclick="savePlan()">목표 저장</button></div>
<h2>결과 넣기 (시드 도구 Calibration 에서 찾은 실제 값)</h2>
<div class="box">
시드 ms <input id="hs"> advance <input id="ha"><br>
<button onclick="result(false)">이로치 아님</button>
<button onclick="result(true)">이로치!</button>
<button class="gray" onclick="result(null)">보정만</button>
</div>
<h2>보정값</h2><div class="box"><span id="cal"></span><br>
시드 ms <input id="c_seed"> advance <input id="c_adv"> <button class="gray" onclick="saveCal()">직접 저장</button></div>
<h2>SID 후보</h2><div class="box" id="sid"></div>
<h2>버튼 순서 (실기에서 맞추기)</h2><div class="box"><table id="route"></table>
<button class="gray" onclick="saveRoute()">순서 저장</button></div>
<pre id="log"></pre>
<script>
async function post(u,b){const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})});
 const j=await r.json();if(!j.ok)alert(j.error);else if(u!='/frlg/attempt')filled=false;load()}
function result(sh){const b={hit_seed_ms:document.getElementById('hs').value,hit_advances:document.getElementById('ha').value};
 if(b.hit_seed_ms===''){delete b.hit_seed_ms;delete b.hit_advances}if(sh!==null)b.shiny=sh;post('/frlg/result',b)}
const RL={power_press_ms:'전원 누르는 시간 ms',off_wait_ms:'끈 뒤 기다림 ms',pre_anchor:'켠 뒤 누를 버튼 [[버튼,ms],...]',
 menu_wait_ms:'켠 뒤 GBA 시작 버튼까지 ms',anchor_button:'GBA 시작 버튼',seed_hold_ms:'시드 버튼 누르고 있는 시간 ms',
 load_after_ms:'뗀 뒤 이어하기 A 까지 ms',recap_b_ms:'지난 이야기 B 연타 ms',b_interval_ms:'B 간격 ms',
 ball_a_presses:'볼 앞 A 횟수',a_interval_ms:'A 간격 ms',final_hold_ms:'마지막 A 누르는 시간 ms',
 margin_ms:'마지막 A 전 여유 ms',after_final_ms:'마지막 A 뒤 기다림 ms'};
let filled=false;const $=id=>document.getElementById(id);
function savePlan(){const b={tid:+$('p_tid').value||0,sid:+$('p_sid').value||0,seed_ms:$('p_seed').value,
 advances:$('p_adv').value,label:$('p_label').value,console:'NDS',game:'lg_jpn',
 settings:[$('p_sound').value,$('p_mode').value,$('p_btn').value,'none','none'].join('_')};
 if($('p_iseed').value)b.initial_seed=$('p_iseed').value;post('/frlg/plan',b)}
function mkSid(){post('/frlg/sid',{tid:+$('p_tid').value,lang:'JPN'})}
function saveCal(){post('/frlg/cal',{seed_ms:+$('c_seed').value||0,advances:+$('c_adv').value||0})}
function saveRoute(){const b={};for(const k in RL){const v=$('r_'+k).value;try{b[k]=JSON.parse(v)}catch(e){b[k]=v}}post('/frlg/route',b)}
async function load(){const s=await (await fetch('/frlg/state')).json();const p=s.plan,t=s.timeline||{};
 if(!filled){filled=true;if(p){$('p_label').value=p.label||'';$('p_tid').value=p.tid;$('p_sid').value=p.sid;
  $('p_seed').value=p.seed_ms;$('p_adv').value=p.advances;
  $('p_iseed').value=p.initial_seed!=null?p.initial_seed.toString(16).toUpperCase().padStart(4,'0'):'';
  $('p_btn').value=p.settings.seed_button;$('p_sound').value=p.settings.sound;$('p_mode').value=p.settings.button_mode}
  else if(s.sid.tid!=null)$('p_tid').value=s.sid.tid;
  $('c_seed').value=s.cal.seed_ms;$('c_adv').value=s.cal.advances;
  $('route').innerHTML=Object.keys(RL).map(k=>`<tr><td>${RL[k]}</td><td><input id="r_${k}" style="width:160px" value='${JSON.stringify(s.route[k]).replace(/^"|"$/g,'')}'></td></tr>`).join('')}
 $('p_sidsel').innerHTML='<option value="">후보에서 고르기</option>'+s.sid.candidates.filter(c=>!s.sid.eliminated.includes(c.sid))
  .map(c=>`<option value="${c.sid}">${c.sid} (@${c.advance})</option>`).join('');
 document.getElementById('plan').innerHTML=p?`<table><tr><td>상태</td><td>${s.status}</td></tr>
 <tr><td>목표</td><td>${p.label||''} 초기 시드 ${p.initial_seed!=null?p.initial_seed.toString(16).toUpperCase():''}</td></tr>
 <tr><td>시드</td><td>${p.seed_ms} ms (보정 뒤 ${t.seed_ms??'-'} ms)</td></tr>
 <tr><td>advances</td><td>${p.advances} (마지막 A ${t.final_ms!=null?(t.final_ms/1000).toFixed(3)+'초':'-'})</td></tr>
 <tr><td>TID/SID</td><td>${p.tid} / ${p.sid}</td></tr></table>${t.error?'<b style="color:#f66">'+t.error+'</b>':''}`
 :'목표 없음 — 아래 목표 설정에 시드 도구 표의 값을 넣고 저장하세요';
 document.getElementById('cal').textContent=`시드 ${s.cal.seed_ms>=0?'+':''}${s.cal.seed_ms} ms, advance ${s.cal.advances>=0?'+':''}${s.cal.advances}`;
 const sd=s.sid;document.getElementById('sid').innerHTML=(sd.tid==null?'TID 없음':`TID ${sd.tid} (${sd.lang}) `+
 (sd.confirmed!=null?`<b class="ok">확정 ${sd.confirmed}</b>`:`다음 후보 <b>${s.next_sid}</b>`)+'<br>'+
 sd.candidates.map(c=>`<span class="${sd.eliminated.includes(c.sid)?'x':''}">${c.sid}<small>@${c.advance}</small></span>`).join(' '));
 document.getElementById('log').textContent=s.log.slice().reverse().join('\n')}
load();setInterval(load,2000)
</script></body></html>"""
