#!/usr/bin/env python3
"""Loopy 캡처보드(구형 3DS·N3DSXL·DS) 확인 (홈서버에서 실행)

  python3 ~/bdsp/tools/capture_3ds_test.py           # 꽂힌 보드 자동, 10초 읽고 fps + 사진 저장
  python3 ~/bdsp/tools/capture_3ds_test.py --board old3ds   # 보드 지정 (n3dsxl / old3ds / oldds)
  python3 ~/bdsp/tools/capture_3ds_test.py --flip    # 3DS 화면이 뒤집혀 보이면

~/3ds_test_top.png, ~/3ds_test_bottom.png, ~/3ds_test_both.png 를 저장한다.
사진 방향이 맞는지 꼭 확인할 것. 뒤집혀 있으면 --flip 으로 다시 찍고,
맞게 나오면 매크로 서비스에 N3DSXL_FLIP=1 을 넣는다.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import cv2  # noqa: E402

import capture_3ds  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--flip", action="store_true")
    ap.add_argument("--board", choices=["n3dsxl", "old3ds", "oldds"])
    ap.add_argument("--seconds", type=float, default=10)
    args = ap.parse_args()

    boards = capture_3ds.list_boards()
    print("찾은 보드: " + (", ".join(f"{n}({s or '시리얼 없음'})" for n, _, s in boards) or "없음"))
    cap = capture_3ds.open_capture(args.board, args.flip)
    print(f"{cap.NAME} 보드 연결됨")
    ok = bad = 0
    last = None
    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < args.seconds:
            fr = cap.read()
            if fr is None:
                bad += 1
                continue
            ok += 1
            last = fr
    finally:
        cap.close()
    dt = time.monotonic() - t0
    print(f"{dt:.1f}초 동안 정상 {ok}장 ({ok / dt:.1f}fps), 버린 프레임/시간초과 {bad}")
    if last is None:
        print("!! 프레임을 하나도 못 받았어요. 3DS가 켜져 있는지, USB3 포트인지 확인하세요.")
        return 1
    top, bot = last
    home = os.path.expanduser("~")
    cv2.imwrite(os.path.join(home, "3ds_test_top.png"), top)
    cv2.imwrite(os.path.join(home, "3ds_test_bottom.png"), bot)
    cv2.imwrite(os.path.join(home, "3ds_test_both.png"), capture_3ds.compose(top, bot))
    print(f"위 화면 밝기 {top.mean():.0f}, 아래 화면 밝기 {bot.mean():.0f}")
    print("저장: ~/3ds_test_top.png ~/3ds_test_bottom.png ~/3ds_test_both.png (방향 확인!)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
