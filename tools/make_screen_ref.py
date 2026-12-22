#!/usr/bin/env python3
"""스위치 화면 기준 이미지 만들기 (내 HOME 화면·테마에 맞추기)

사용법
  python3 tools/make_screen_ref.py home <HOME 화면 캡처.png>   → home_ref.png
  python3 tools/make_screen_ref.py grip <그립/순서 변경 화면 캡처.png>   → grip_ref.png

캡처는 tools/capture_test.py (~/capture_test.png) 나 웹 화면 저장으로 얻은 1280x720 또는 640x360 이미지.
bdsp_reset.py 의 is_home / is_grip_screen 과 같은 방법으로 자른다. 결과는 이 저장소 폴더에 저장.
"""
import os
import sys

import cv2

AN_W, AN_H = 640, 360
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("home", "grip"):
        raise SystemExit(__doc__)
    kind, src = sys.argv[1], sys.argv[2]
    im = cv2.imread(src)
    if im is None:
        raise SystemExit(f"이미지를 못 읽었어요: {src}")
    im = cv2.resize(im, (AN_W, AN_H), interpolation=cv2.INTER_AREA)
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    if kind == "home":
        ref, out = g[250:306, 110:530], "home_ref.png"            # HOME 아래 아이콘 줄
    else:
        ref = cv2.resize(g[100:300, 40:600], (140, 50), interpolation=cv2.INTER_AREA)
        out = "grip_ref.png"                                       # 그립/순서 변경 화면
    path = os.path.join(HERE, out)
    cv2.imwrite(path, ref)
    print(f"저장: {path} ({ref.shape[1]}x{ref.shape[0]})")


if __name__ == "__main__":
    main()
