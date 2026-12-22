#!/usr/bin/env python3
"""캡처보드 테스트: 2초 안정화 후 화면 저장 + 밝기/프레임 수 확인"""
import os
import time
import cv2

DEVICE = 0
SAVE_PATH = os.path.expanduser("~/capture_test.png")

cap = cv2.VideoCapture(DEVICE, cv2.CAP_V4L2)
cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
cap.set(cv2.CAP_PROP_FPS, 30)
if not cap.isOpened():
    raise SystemExit("캡처보드를 열 수 없어요.")

start = time.time()
frame = None
while time.time() - start < 2.0:
    ok, f = cap.read()
    if ok:
        frame = f
        print(f"{time.time() - start:4.1f}초  밝기 {f.mean():5.1f}")

if frame is None:
    raise SystemExit("화면을 하나도 읽지 못했어요.")

cv2.imwrite(SAVE_PATH, frame)
h, w = frame.shape[:2]
print(f"\n저장 완료: {SAVE_PATH} ({w}x{h}, 밝기 {frame.mean():.1f})")

n = 60
t0 = time.time()
for _ in range(n):
    cap.read()
print(f"초당 약 {n / (time.time() - t0):.1f}프레임")
cap.release()
