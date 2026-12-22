#!/usr/bin/env python3
"""PicoDS(직접 만든 초판 DS 캡처) 맞추기 도구. 서버에서 실행.

  python3 tools/pico_ds_calibrate.py info            # 펌웨어 상태 (프레임 수, 화면당 줄 수)
  python3 tools/pico_ds_calibrate.py raw             # 신호 극성·클럭 분석 + 추천 설정
  python3 tools/pico_ds_calibrate.py snap            # 화면 한 장 → ~/pico_ds_snap.png
  python3 tools/pico_ds_calibrate.py sweep lead      # lead 0~7 을 바꿔 가며 ~/pico_ds_lead<n>.png
  python3 tools/pico_ds_calibrate.py sweep delay     # delay 0~8
  python3 tools/pico_ds_calibrate.py set lead=5 ispl=1   # ~/pico_ds.json 에 저장 (매크로가 씀)
  python3 tools/pico_ds_calibrate.py press A 0.1     # 버튼 시험 (POWER 도 가능)

DS 게임 화면은 오른쪽·왼쪽 끝이 잘리거나 밀려 보이면 lead, 픽셀이 지글거리면 delay,
위·아래 화면이 바뀌어 보이면 swap=1, 위아래로 밀리면 vlead 를 조정한다.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

import capture_pico  # noqa: E402

HOME = os.path.expanduser("~")
CFG = os.path.join(HOME, "pico_ds.json")


def save_cfg(cfg):
    with open(CFG, "w") as f:
        json.dump(cfg, f, indent=1)


def grab(cap, tries=20):
    for _ in range(tries):
        fr = cap.read(500)
        if fr is not None:
            return fr
    raise SystemExit("화면이 안 들어와요. raw 로 신호부터 확인하세요")


def both(top, bottom):
    return np.vstack([top, np.full((8, top.shape[1], 3), 64, np.uint8), bottom])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["info", "raw", "snap", "sweep", "set", "press"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--port", default=None)
    a = ap.parse_args()
    cfg = capture_pico.load_config()

    if a.cmd == "set":
        for kv in a.args:
            k, v = kv.split("=", 1)
            cfg[k] = int(v)
        save_cfg(cfg)
        print(f"{CFG}: {cfg}")
        return

    if a.cmd == "press":
        ctl = capture_pico.PicoController("ds", a.port)
        down = float(a.args[1]) if len(a.args) > 1 else 0.1
        ctl.press(a.args[0] if a.args else "A", down)
        print("눌렀어요")
        return

    link = capture_pico.PicoLink.get(a.port)
    link.open()
    line = capture_pico.config_line(cfg)
    if line:
        link.ask(line, "ok config")

    if a.cmd == "info":
        time.sleep(0.5)
        print(link.ask("I", "picods") or "응답 없음 (펌웨어 확인)")
    elif a.cmd == "raw":
        # 펌웨어는 입력 반전 설정을 적용한 채로 기록하므로, 분석할 때는 반전을 끈다
        link.ask(capture_pico.config_line(dict(cfg, ispl=0, igsp=0)), "ok config")
        try:
            rate, samples = link.raw_capture()
        finally:
            if line:
                link.ask(line, "ok config")
        res = capture_pico.analyze_raw(samples, rate)
        print(capture_pico.format_analysis(res))
        print(f"저장하려면: python3 {sys.argv[0]} set ispl={res['ispl']} igsp={res['igsp']}")
        np.save(os.path.join(HOME, "pico_ds_raw.npy"), samples)
        print(f"원시 데이터: {HOME}/pico_ds_raw.npy")
    elif a.cmd == "snap":
        cap = capture_pico.PicoDS(a.port, cfg).open()
        top, bot = grab(cap)
        path = os.path.join(HOME, "pico_ds_snap.png")
        cv2.imwrite(path, both(top, bot))
        cap.close()
        print(path)
    elif a.cmd == "sweep":
        key = a.args[0] if a.args else "lead"
        values = range(0, 8) if key == "lead" else range(0, 9) if key == "delay" else range(0, 2)
        cap = capture_pico.PicoDS(a.port, cfg).open()
        for v in values:
            c = dict(cfg, **{key: v})
            link.ask(capture_pico.config_line(c), "ok config")
            time.sleep(0.2)
            link.frames.clear()
            top, bot = grab(cap)
            path = os.path.join(HOME, f"pico_ds_{key}{v}.png")
            cv2.imwrite(path, both(top, bot))
            print(path)
        cap.close()
        print(f"가장 반듯한 값을 골라: python3 {sys.argv[0]} set {key}=<값>")


if __name__ == "__main__":
    main()
