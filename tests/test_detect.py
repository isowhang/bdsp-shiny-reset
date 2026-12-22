#!/usr/bin/env python3
"""녹화 화면으로 판별 함수들을 오프라인 검증 (Pi/스위치 없이 PC에서 실행 가능)
실행:  python3 tests/test_detect.py   (opencv-python, numpy 필요)
nxbt가 없는 환경을 위해 가짜 nxbt 모듈을 끼워 넣는다."""
import os
import sys
import glob
import types

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures")

fake = types.ModuleType("nxbt")
fake.Buttons = types.SimpleNamespace(HOME="HOME", X="X", A="A", DPAD_UP="DPAD_UP")
fake.PRO_CONTROLLER = 0
sys.modules["nxbt"] = fake
sys.path.insert(0, ROOT)
import bdsp_reset as br  # noqa: E402

br.check_flags = lambda: None


def load_encounter():
    fs = sorted(glob.glob(os.path.join(FIX, "encounter_normal", "*.jpg")))
    return [(i + 1, float(os.path.basename(f)[:-4]), cv2.imread(f))
            for i, f in enumerate(fs)]


class FakeGrabber:
    def __init__(self, items):
        self.items = items

    def frames_after(self, seq):
        return [x for x in self.items if x[0] > seq]

    def current_seq(self):
        return 0


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    return cond


def main():
    ok = True
    enc = load_encounter()
    home = [cv2.imread(f) for f in sorted(glob.glob(os.path.join(FIX, "home_menu", "*.jpg")))]

    ok &= check("HOME 화면 인식", all(br.is_home(h) for h in home))
    ok &= check("게임 화면을 HOME으로 오인 안 함", not any(br.is_home(im) for _, _, im in enc))
    sf = [t for _, t, im in enc if br.is_start_field(im)]
    ok &= check(f"시작 위치 필드 인식 (16.9~18.6초, 실제 {sf[0]}~{sf[-1]})",
                sf and 16.5 < sf[0] and sf[-1] < 18.7)
    ok &= check("배틀 전(23초 이전)에 배틀로 오인 안 함",
                not any(br.in_battle(im) for _, t, im in enc if t < 23))
    menu = cv2.imread(os.path.join(FIX, "battle_command_menu.jpg"))
    ok &= check("명령 메뉴 인식", br.is_command_menu(menu) and br.in_battle(menu))
    # 1697번째 리셋: 디아루가 포효 클로즈업의 붉은 하늘을 '싸운다' 버튼으로 오인 -> no_box 정지
    roar = cv2.imread(os.path.join(FIX, "battle_roar_closeup.jpg"))
    ok &= check("포효 클로즈업을 명령 메뉴로 오인 안 함", not br.is_command_menu(roar))
    # 빨간색을 더 진하게 만들어도(실제 프레임은 저장본보다 빨강이 조금 더 강했음) 오인 안 함
    hsv = cv2.cvtColor(roar, cv2.COLOR_BGR2HSV)
    hsv[:, :, 1] = np.clip(hsv[:, :, 1].astype(int) + 60, 0, 255).astype(np.uint8)
    ok &= check("붉은 배경이 더 강해도 오인 안 함",
                not br.is_command_menu(cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)))
    ok &= check("명령 메뉴 영역만 붙여 넣으면 인식",
                br.is_command_menu(np.where(np.arange(640)[None, :, None] >= 500, menu, roar)
                                   .astype(np.uint8)))

    m, _, why = br.watch_encounter(FakeGrabber(enc), 17.0, 0.5)
    ok &= check(f"일반 개체 측정 {m}", m is not None and not br.judge(m, br.DEFAULT_BASE))

    # 반짝임 1.5초 삽입 (첫 대사가 닫힌 뒤 시간을 밀어냄)
    delayed = [(s, t + (1.5 if t > 32.6 else 0), im) for s, t, im in enc]
    m, _, _ = br.watch_encounter(FakeGrabber(delayed), 17.0, 0.5)
    ok &= check(f"반짝임 지연 감지 {br.judge(m, br.DEFAULT_BASE)}",
                any(r.startswith("sparkle") for r in br.judge(m, br.DEFAULT_BASE)))

    # 색을 청록으로 이동 (이로치 흉내)
    teal = []
    for s, t, im in enc:
        hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
        h = hsv[:, :, 0].astype(int)
        mask = (h >= 100) & (h <= 130)
        h[mask] -= 20
        hsv[:, :, 0] = h.astype(np.uint8)
        teal.append((s, t, cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)))
    m, _, _ = br.watch_encounter(FakeGrabber(teal), 17.0, 0.5)
    r = br.judge(m, br.DEFAULT_BASE)
    ok &= check(f"색 변화 감지 {r}", "blue_down" in r or "teal_up" in r)

    # 모부기 입구 표지판 (주인공 왼쪽 표지판 판자). 입구 정지는 < SIGN_ZMAD, 그 밖은 확실히 큼
    tf = os.path.join(FIX, "turtwig_field")
    br.SIGN_ROI = (170, 198, 193, 262)
    br.SIGN_REF = cv2.imread(os.path.join(ROOT, "field_sign_ref_turtwig.png"), cv2.IMREAD_GRAYSCALE)

    def sign(name):
        return br.sign_score(cv2.imread(os.path.join(tf, name)))

    for name in ("entrance_rec1.jpg", "entrance_rec2.jpg", "entrance_rec3.jpg",
                 "entrance_stuck_20261216.jpg", "entrance_cloud_shadow.jpg"):
        s = sign(name)
        ok &= check(f"입구 표지판 {name} {s:.2f}", s < br.SIGN_ZMAD)
    for name in ("moving_start.jpg", "moved_up.jpg", "fade_dark.jpg",
                 "battle_flash.jpg", "before_launch.jpg"):
        s = sign(name)
        ok &= check(f"입구 아님 {name} {s:.2f}", s > br.SIGN_ZMAD + 0.25)
    # 구름 그림자: 필드 전체는 기준과 0.9 까지 달라지지만 표지판은 그대로 → 움직임으로 보지 않음
    cloud = cv2.imread(os.path.join(tf, "entrance_cloud_shadow.jpg"))
    br._field_seen["crop"] = np.zeros((32, 140), np.uint8)
    old_norm, br.FIELD_NORM = br.FIELD_NORM, True
    ok &= check("구름 그림자를 위로 이동으로 오인 안 함", not br.moved_from_field(cloud))
    ok &= check("걷기 시작하면 이동으로 봄",
                br.moved_from_field(cv2.imread(os.path.join(tf, "moving_start.jpg"))))
    br.FIELD_NORM = old_norm
    br._field_seen["crop"] = None
    br.SIGN_ROI = br.SIGN_REF = None

    # 스타팅 가방: 밤에도 알아보고, 입구·이동·배틀 화면은 가방으로 보지 않음
    def rd(name):
        return cv2.resize(cv2.imread(os.path.join(tf, name)), (br.AN_W, br.AN_H))
    ok &= check("밤 가방 화면 인식", br.is_bag_open(rd("bag_night.jpg")))
    ok &= check("밤 확인 창 인식", br.is_bag_open(rd("prompt_night.jpg")))
    for name in ("entrance_rec1.jpg", "entrance_cloud_shadow.jpg", "moved_up.jpg",
                 "moving_start.jpg", "battle_flash.jpg", "before_launch.jpg", "fade_dark.jpg",
                 "entrance_stuck_20261216.jpg", "entrance_rec2.jpg"):
        ok &= check(f"가방 아님 {name}", not br.is_bag_open(rd(name)))

    print("\n모두 통과" if ok else "\n실패한 항목이 있어요")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
