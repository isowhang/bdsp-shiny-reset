#!/usr/bin/env python3
"""녹화 프레임 한 장으로 시작 위치 기준 이미지(field_ref_<대상>.png)를 만든다.
bdsp_reset.is_start_field 와 같은 방법(영역 자르기 → 그레이 → 140x40)으로 만든다.

사용법
  python3 tools/make_field_ref.py <시작 위치 프레임.jpg> <출력.png> [확인할 녹화 폴더]
  예) python3 tools/make_field_ref.py rec/017.20.jpg field_ref_regice.png rec/

녹화 폴더를 주면 모든 프레임과의 차이를 출력한다.
시작 위치에 서 있는 프레임은 8 미만, 나머지는 충분히 커야(디아루가: 16 이상) 쓸 수 있다.
"""
import os
import sys
import glob

import cv2

ROI = (180, 340, 40, 600)      # bdsp_reset.is_start_field 와 같아야 함
SIZE = (140, 40)
FIELD_MAD = 8.0


def ref_of(im):
    y0, y1, x0, x1 = ROI
    roi = cv2.cvtColor(im[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    return cv2.resize(roi, SIZE, interpolation=cv2.INTER_AREA)


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    src, dst = sys.argv[1], sys.argv[2]
    im = cv2.imread(src)
    if im is None or im.shape[:2] != (360, 640):
        raise SystemExit("640x360 녹화 프레임을 주세요.")
    ref = ref_of(im)
    cv2.imwrite(dst, ref)
    print(f"저장: {dst}")

    if len(sys.argv) > 3:
        hits = []
        for f in sorted(glob.glob(os.path.join(sys.argv[3], "*.jpg"))):
            d = float(cv2.absdiff(ref_of(cv2.imread(f)), ref).mean())
            mark = "  <- 시작 위치" if d < FIELD_MAD else ""
            print(f"{os.path.basename(f)}  차이 {d:5.1f}{mark}")
            if d < FIELD_MAD:
                hits.append(os.path.basename(f))
        print(f"\n시작 위치로 인식된 프레임 {len(hits)}개: "
              f"{hits[0] if hits else '-'} ~ {hits[-1] if hits else '-'}")


if __name__ == "__main__":
    main()
