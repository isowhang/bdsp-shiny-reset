#!/usr/bin/env python3
"""캡처 화면 실시간 보기 + 터치하면 인카운터 녹화 (이미지 + CSV)
- 화면 터치 / 스페이스바: 40초 녹화 시작
- 왼쪽 위 모서리 터치 / q / Esc: 종료
주의: 매크로(bdsp_reset.py)가 캡처보드를 쓰는 동안에는 실행할 수 없음.
데스크톱 화면이 있어야 함 (Pi 화면의 터미널에서 실행)."""
import os
import csv
import time
import datetime
import cv2

DEVICE = 0
CAP_W, CAP_H = 1280, 720       # 느리면 640, 480 으로 낮추기
SCREEN_W, SCREEN_H = 800, 450  # 7인치 화면 표시 크기
WIDTH, HEIGHT = 640, 360       # 분석/저장용 크기 (bdsp_reset.py 좌표 기준과 동일)
DURATION = 40                  # 녹화 시간 (초)
SAVE_INTERVAL = 0.1            # 0.1초마다 이미지 저장

WIN = "BDSP capture"

cap = cv2.VideoCapture(DEVICE, cv2.CAP_V4L2)
cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAP_W)
cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAP_H)
cap.set(cv2.CAP_PROP_FPS, 30)
if not cap.isOpened():
    raise SystemExit("캡처보드를 열 수 없어요.")

cv2.namedWindow(WIN, cv2.WND_PROP_FULLSCREEN)
cv2.setWindowProperty(WIN, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

rec = {"on": False, "start": 0.0, "last_save": -1.0,
       "dir": None, "rows": [], "msg": "", "msg_until": 0.0, "quit": False}


def start_recording():
    if rec["on"]:
        return
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    rec["dir"] = os.path.expanduser(f"~/encounter_rec/{stamp}")
    os.makedirs(rec["dir"], exist_ok=True)
    rec.update(on=True, start=time.time(), last_save=-1.0, rows=[])
    print(f"녹화 시작: {rec['dir']}")


def stop_recording():
    with open(f"{rec['dir']}/log.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "brightness", "R", "G", "B", "bottom_brightness"])
        w.writerows(rec["rows"])
    print(f"녹화 완료: {rec['dir']} ({len(rec['rows'])}프레임)")
    rec["on"] = False
    rec["msg"] = "SAVED"
    rec["msg_until"] = time.time() + 3


def on_mouse(event, x, y, flags, param):
    if event == cv2.EVENT_LBUTTONDOWN:
        if x < 120 and y < 80:        # 왼쪽 위 모서리 터치 = 종료
            rec["quit"] = True
        else:                          # 나머지 터치 = 녹화 시작
            start_recording()


cv2.setMouseCallback(WIN, on_mouse)

print("화면 터치(또는 스페이스바): 녹화 시작 / 왼쪽 위 터치, q, Esc: 종료")
fps_t, fps_n, fps = time.time(), 0, 0.0

while True:
    ok, frame = cap.read()
    if not ok:
        continue
    small = cv2.resize(frame, (WIDTH, HEIGHT))
    now = time.time()

    if rec["on"]:
        t = now - rec["start"]
        b, g, r = [float(v) for v in small.mean(axis=(0, 1))]
        bottom = float(small[int(HEIGHT * 0.75):, :].mean())
        rec["rows"].append([f"{t:.2f}", f"{(b + g + r) / 3:.1f}",
                            f"{r:.1f}", f"{g:.1f}", f"{b:.1f}",
                            f"{bottom:.1f}"])
        if t - rec["last_save"] >= SAVE_INTERVAL:
            cv2.imwrite(f"{rec['dir']}/{t:06.2f}.jpg", small,
                        [cv2.IMWRITE_JPEG_QUALITY, 80])
            rec["last_save"] = t
        if t >= DURATION:
            stop_recording()

    view = cv2.resize(frame, (SCREEN_W, SCREEN_H))
    fps_n += 1
    if now - fps_t >= 1.0:
        fps, fps_t, fps_n = fps_n / (now - fps_t), now, 0
    cv2.putText(view, f"{fps:.0f} fps", (10, 25),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
    if rec["on"]:
        left = DURATION - (now - rec["start"])
        cv2.circle(view, (SCREEN_W - 120, 22), 9, (0, 0, 255), -1)
        cv2.putText(view, f"REC {left:4.1f}s", (SCREEN_W - 105, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
    elif now < rec["msg_until"]:
        cv2.putText(view, rec["msg"], (SCREEN_W - 110, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
    else:
        cv2.putText(view, "TAP TO REC", (SCREEN_W - 160, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
    cv2.imshow(WIN, view)

    key = cv2.waitKey(1) & 0xFF
    if key == ord(" "):
        start_recording()
    elif key in (ord("q"), 27) or rec["quit"]:
        if rec["on"]:
            stop_recording()
        break

cap.release()
cv2.destroyAllWindows()
