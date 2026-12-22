#!/usr/bin/env python3
"""화면 없이(SSH로) 캡처 화면을 녹화 — 새 리셋 대상의 기준값을 잡을 때 사용.

record_encounter.py 와 같은 형식(640x360 jpg 0.1초 간격 + log.csv)으로 저장하므로
tests/fixtures/encounter_normal 처럼 바로 분석/테스트에 쓸 수 있다.

사용법 (매크로가 꺼져 있어야 함: 캡처보드를 같이 못 씀)
  홈서버: python3 ~/bdsp/tools/record_headless.py regice 60
  Pi 단독: ~/nxbt_env/bin/python ~/tools/record_headless.py regice 60
  → 3초 뒤부터 60초 녹화. 그동안 실제 컨트롤러로 게임을 직접 진행한다.
     (예: 저장 위치에서 시작 → 받침대 A → 배틀 → "다녀와! ○○!" 까지)
  → ~/encounter_rec/regice_YYYYMMDD_HHMMSS/ 에 저장
"""
import os
import sys
import csv
import time
import datetime

import cv2

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import machines
    DEVICE = machines.resolve_device(os.environ.get("BDSP_VIDEO_DEVICE"))   # 꽂힌 캡처보드 자동 탐색
except ImportError:
    DEVICE = 0
CAP_W, CAP_H = 1280, 720
WIDTH, HEIGHT = 640, 360       # bdsp_reset.py 좌표 기준과 같은 크기
SAVE_INTERVAL = 0.1
# 녹화 중에도 웹 모니터에서 화면을 볼 수 있게 매크로와 같은 미리보기 파일을 씀
PREVIEW_JPG = "/dev/shm/bdsp_preview.jpg"
PREVIEW_PNG = "/dev/shm/bdsp_preview.png"


def write_preview(path, img, params):
    tmp = path + ".tmp" + os.path.splitext(path)[1]
    try:
        cv2.imwrite(tmp, img, params)
        os.replace(tmp, path)
    except (OSError, cv2.error):
        pass


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "rec"
    duration = float(sys.argv[2]) if len(sys.argv) > 2 else 40.0

    cap = cv2.VideoCapture(DEVICE, cv2.CAP_V4L2)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAP_W)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAP_H)
    cap.set(cv2.CAP_PROP_FPS, 30)
    if not cap.isOpened():
        raise SystemExit("캡처보드를 열 수 없어요. 매크로가 켜져 있으면 먼저 끄세요.")

    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out = os.path.expanduser(f"~/encounter_rec/{name}_{stamp}")
    os.makedirs(out, exist_ok=True)

    # 캡처보드는 스트림을 연 직후 몇 초 동안 완전히 균일한 빈 화면을 줄 수 있음
    warm = time.time()
    while time.time() - warm < 5:
        ok, frame = cap.read()
        if ok and frame.std() > 1:
            break

    for i in (3, 2, 1):
        print(f"{i}...", flush=True)
        time.sleep(1)
    print(f"녹화 시작 ({duration:.0f}초): {out}", flush=True)

    rows, last_save, last_report = [], -1.0, 0.0
    last_jpg = last_png = -1.0
    start = time.time()
    while True:
        ok, frame = cap.read()
        if not ok:
            continue
        t = time.time() - start
        if t >= duration:
            break
        small = cv2.resize(frame, (WIDTH, HEIGHT))
        b, g, r = [float(v) for v in small.mean(axis=(0, 1))]
        bottom = float(small[int(HEIGHT * 0.75):, :].mean())
        rows.append([f"{t:.2f}", f"{(b + g + r) / 3:.1f}",
                     f"{r:.1f}", f"{g:.1f}", f"{b:.1f}", f"{bottom:.1f}"])
        if t - last_save >= SAVE_INTERVAL:
            cv2.imwrite(f"{out}/{t:06.2f}.jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])
            last_save = t
        if t - last_jpg >= 1 / 15:
            last_jpg = t
            write_preview(PREVIEW_JPG, cv2.resize(frame, (960, 540), interpolation=cv2.INTER_AREA),
                          [cv2.IMWRITE_JPEG_QUALITY, 85])
        if t - last_png >= 0.2:
            last_png = t
            write_preview(PREVIEW_PNG, cv2.resize(small, (512, 288)), [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if t - last_report >= 5:
            print(f"  {t:4.0f}초 / {duration:.0f}초 ({len(rows) / max(t, 0.1):.1f} fps)", flush=True)
            last_report = t

    cap.release()
    with open(f"{out}/log.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "brightness", "R", "G", "B", "bottom_brightness"])
        w.writerows(rows)
    print(f"녹화 완료: {out} ({len(rows)}프레임)")


if __name__ == "__main__":
    main()
