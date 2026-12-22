"""리셋 대상(전설 포켓몬)별 설정과 기록 파일 경로.

매크로(bdsp_reset.py, root)와 웹 모니터(web_monitor.py, 일반 사용자)가 같이 쓴다.
파이썬 기본 기능만 사용한다 (웹 모니터는 venv 밖의 python3로 실행됨).

현재 대상은 ~/bdsp_target 파일에 이름을 적어서 고른다 (없으면 dialga).
매크로는 시작할 때 한 번만 읽는다 → 대상을 바꾸려면 매크로를 껐다 켜야 한다.

새 대상 추가 순서
  1) 세이브를 만들고 tools/record_headless.py 로 일반 인카운터를 녹화
  2) tools/make_field_ref.py 로 시작 위치 기준 이미지(field_ref_<이름>.png) 생성
  3) 녹화를 분석해서 default_base(시간 기준값)와 색 설정을 채우고 ready=True
  4) tests/test_detect.py 에 그 대상 녹화로 검증 추가
"""
import os

DEFAULT_TARGET = "dialga"

TARGETS = {
    "dialga": {
        "label": "디아루가",
        "dex": 483,                 # 전국도감 번호 (웹·앱에 이로치 도트 표시)
        "game": "브다샤펄",        # 화면·목록에 게임기 대신 보여 줄 게임 이름
        "platform": "switch",   # platforms.py 의 게임기 이름
        "field_ref": "field_ref.png",
        # step_up: 한 칸 아래에서 위를 보고 저장 → 위로 한 칸 이동 후 말 걸기
        # talk   : 바로 앞에서 저장 → 이동 없이 A (예: 람아라 공원 받침대)
        "approach": "step_up",
        # 배틀 대사 상자 판별: 가운데 영역 평균 밝기 상한 (배경이 밝으면 조정 필요)
        "textbox_mid_max": 215,
        # 색 판정: [y0, y1, x0, x1] 영역에서 채도>70, 명도>60 인 픽셀 중
        #   main = 일반 개체 몸통 색 비율 (이로치면 떨어짐)
        #   alt  = 이로치 몸통 색 비율 (이로치면 늘어남)
        "color_roi": (220, 330, 220, 400),
        "color_main": (100, 130),   # 파랑
        "color_alt": (75, 99),      # 청록
        "color_names": ("파랑", "청록"),
        "color_check": True,
        "main_drop": 0.5,           # main 이 기준의 이 배수 아래로 떨어지면 의심
        "alt_rise": 0.05,           # alt 가 기준보다 이만큼 늘면 의심
        # 녹화에서 잰 일반 개체 값 (이후 최근 일반 개체 20개 중앙값으로 자동 보정)
        "default_base": {"delta": 6.72, "delta2": 1.84, "blue": 0.29, "teal": 0.01},
        "ready": True,
    },
    "regice": {
        "label": "레지아이스",
        "dex": 378,                 # 전국도감 번호 (웹·앱에 이로치 도트 표시)
        "game": "브다샤펄",        # 화면·목록에 게임기 대신 보여 줄 게임 이름
        "platform": "switch",   # platforms.py 의 게임기 이름
        "field_ref": "field_ref_regice.png",
        "approach": "talk",         # 람아라 공원 발견의 방, 받침대 앞에서 저장 (실기 확인 필요)
        "textbox_mid_max": 215,     # 배경(동굴)이 밝으면 녹화 보고 조정
        "color_roi": (220, 330, 220, 400),   # 녹화 보고 레지아이스 몸통 위치로 조정
        "color_main": (90, 110),    # 임시값. 일반/이로치 차이가 작아 녹화로 확인 필요
        "color_alt": (110, 130),    # 임시값
        "color_names": ("색1", "색2"),
        # 이로치가 '아주 약간 진한 파랑'이라 색 판정은 검증 전까지 끔.
        # 주 판정은 반짝임 연출 시간(delta2)
        "color_check": False,
        "main_drop": 0.5,
        "alt_rise": 0.05,
        "default_base": None,       # 녹화로 잴 때까지 없음
        "ready": False,             # 세이브·녹화·기준값 준비 전에는 매크로가 시작을 거부
    },
    "turtwig": {
        "label": "모부기",
        "dex": 387,                 # 전국도감 번호 (웹·앱에 이로치 도트 표시)
        "game": "브다샤펄",        # 화면·목록에 게임기 대신 보여 줄 게임 이름
        "platform": "switch",   # platforms.py 의 게임기 이름
        "field_ref": "field_ref_turtwig.png",
        # starter: 시정호수 입구(201번도로 쪽)에서 저장 → 시작 위치 확인 → 위로 한 칸 → 라이벌 대사
        #   → 호수 이벤트 → 가방(커서 기본 = 모부기)
        #   → 예/아니요(처음 커서 '아니요' → ↑ 후 A) → 야생 찌르꼬 배틀. 나머지는 A (2026-12-16 녹화 3회로 확인). 배틀 신호가 보이면 A 중단.
        # 시작 위치 비교 영역: 아래쪽 대사 상자 자리는 뺌 (정지 0.6~1.0, 이동 후 17 이상)
        "field_roi": (180, 310, 40, 600),
        "field_norm": True,         # 바깥이라 시간대 밝기 변화 → 밝기 맞춰 비교 + 성공할 때마다 기준 갱신
        # 주인공 왼쪽 표지판 판자 (640x360 기준 y0,y1,x0,x1). 이게 맞아야 보조 조건으로 입구 도착 인정
        "field_sign_roi": (170, 198, 193, 262),
        "field_sign_ref": "field_sign_ref_turtwig.png",
        # 측정 (watch_starter): delta  = "나타났다!" → "가랏! 모부기!" (일반 2.17~2.30초)
        #                       delta2 = "가랏! 모부기!" → '싸운다' 버튼 (일반 4.53~4.57초)
        #   이로치는 모부기가 나온 뒤 반짝임이 들어가 delta2 가 약 1초 늘어남
        "approach": "starter",
        "starter": "turtwig",       # 가방에서 고를 포켓몬 (bdsp_reset.STARTERS)
        "textbox_mid_max": 215,
        # 색: 메뉴가 뜬 순간 왼쪽 아래 모부기 몸통. 이로치는 몸이 청록색 (사용자가 준 이로치 화면으로 확인)
        #   일반(녹화 3회): 연두 0.14~0.16, 청록 0.000   이로치 화면: 연두 0.085, 청록 0.17
        #   배경 풀은 색상 46~70 이라 청록 범위(85~105)에 안 들어감
        "color_roi": (205, 260, 150, 240),
        "color_main": (31, 45),     # 일반 몸통 연두
        "color_alt": (85, 105),     # 이로치 몸통 청록
        "color_names": ("연두", "청록"),
        "color_check": True,
        "main_drop": None,          # 밤에는 조명 때문에 연두가 0.30 → 0.11 로 떨어짐 (일반 개체 오탐) → 청록 증가만 봄
        "alt_rise": 0.02,           # 일반 3,135번이 전부 청록 0.000 (2026-12-20), 이로치 캡처는 0.204 → 0.05 에서 낮춤
        "default_base": {"delta": 2.22, "delta2": 4.55, "blue": 0.15, "teal": 0.0},
        "ready": True,
    },
    # 불꽃숭이/팽도리: 모부기와 같은 세이브. 가방에서 → 1칸 / 2칸.
    # 확인 창 원 테두리 색(불꽃숭이 빨강, 팽도리 파랑)으로 고른 포켓몬을 확인한 뒤 '예' (색은 실기 확인 필요).
    # 시간 기준값은 모부기 값으로 시작하고 일반 개체 3번 뒤부터 자기 중앙값으로 바뀜.
    # 색 판정: 둘 다 사용자가 준 이로치 사진으로 켬 (불꽃숭이 자홍, 팽도리 청록)
    "chimchar": {
        "label": "불꽃숭이",
        "dex": 390,                 # 전국도감 번호 (웹·앱에 이로치 도트 표시)
        "game": "브다샤펄",        # 화면·목록에 게임기 대신 보여 줄 게임 이름
        "platform": "switch",   # platforms.py 의 게임기 이름
        "field_ref": "field_ref_turtwig.png",
        "field_roi": (180, 310, 40, 600),
        "field_norm": True,         # 바깥이라 시간대 밝기 변화 → 밝기 맞춰 비교 + 성공할 때마다 기준 갱신
        # 주인공 왼쪽 표지판 판자 (640x360 기준 y0,y1,x0,x1). 이게 맞아야 보조 조건으로 입구 도착 인정
        "field_sign_roi": (170, 198, 193, 262),
        "field_sign_ref": "field_sign_ref_turtwig.png",
        "approach": "starter",
        "starter": "chimchar",
        "textbox_mid_max": 215,
        # 색: 이로치는 몸이 분홍/자홍 (사용자가 준 이로치 화면: 자홍 0.30, 모부기 일반 화면 같은 영역 0.004).
        #   일반 불꽃숭이(주황·갈색)는 녹화가 없어서 처음 3번 일반 판정 뒤 중앙값으로 기준이 맞춰짐
        "color_roi": (140, 300, 120, 230),
        "color_main": (5, 20),      # 일반 몸통 주황
        "color_alt": (150, 179),    # 이로치 몸통 자홍
        "color_names": ("주황", "자홍"),
        "color_check": True,
        "main_drop": None,          # 시간대 조명 변화로 떨어질 수 있음 → 자홍 증가만 봄
        "alt_rise": 0.05,
        "default_base": {"delta": 2.22, "delta2": 4.55, "blue": 0.0, "teal": 0.0},
        "ready": True,
    },
    "piplup": {
        "label": "팽도리",
        "dex": 393,                 # 전국도감 번호 (웹·앱에 이로치 도트 표시)
        "game": "브다샤펄",        # 화면·목록에 게임기 대신 보여 줄 게임 이름
        "platform": "switch",   # platforms.py 의 게임기 이름
        "field_ref": "field_ref_turtwig.png",
        "field_roi": (180, 310, 40, 600),
        "field_norm": True,         # 바깥이라 시간대 밝기 변화 → 밝기 맞춰 비교 + 성공할 때마다 기준 갱신
        # 주인공 왼쪽 표지판 판자 (640x360 기준 y0,y1,x0,x1). 이게 맞아야 보조 조건으로 입구 도착 인정
        "field_sign_roi": (170, 198, 193, 262),
        "field_sign_ref": "field_sign_ref_turtwig.png",
        "approach": "starter",
        "starter": "piplup",
        "textbox_mid_max": 215,
        # 색: 이로치는 머리·몸이 밝은 청록 (사용자가 준 이로치 화면: 몸통 색상 80~89 가 대부분, 청록 0.51).
        #   일반은 짙은 파랑(100~125). 모부기 일반 화면 같은 영역의 청록은 0.001 (배경 풀·나무는 안 걸림).
        #   일반 팽도리 녹화가 없어서 처음 3번 일반 판정 뒤 중앙값으로 기준이 맞춰짐
        "color_roi": (140, 300, 120, 230),
        "color_main": (100, 125),   # 일반 몸통 짙은 파랑
        "color_alt": (78, 99),      # 이로치 몸통 청록
        "color_names": ("파랑", "청록"),
        "color_check": True,
        "main_drop": None,          # 시간대 조명 변화로 떨어질 수 있음 → 청록 증가만 봄
        "alt_rise": 0.05,
        "default_base": {"delta": 2.22, "delta2": 4.55, "blue": 0.0, "teal": 0.0},
        "ready": True,
    },
}


def current_target(home, path=None):
    """~/bdsp_target (기기가 여러 대면 machines.files()["target"]) 에 적힌 대상 이름
    (없거나 모르는 이름이면 dialga)"""
    try:
        with open(path or os.path.join(home, "bdsp_target")) as f:
            name = f.read().strip()
    except (FileNotFoundError, PermissionError):
        return DEFAULT_TARGET
    return name if name in TARGETS else DEFAULT_TARGET


def paths(name, home):
    """대상별 기록 파일 경로.
    디아루가는 1,700회 넘게 쌓인 기존 파일을 그대로 쓰고,
    새 대상은 ~/bdsp_<이름>/ 폴더 안에 따로 모은다."""
    if name == "dialga":
        return {
            "dir": home,
            "count": f"{home}/bdsp_reset_count.txt",
            "base": f"{home}/bdsp_baseline.json",
            "log": f"{home}/bdsp_detect_log.csv",
            "shots": f"{home}/bdsp_shots",
            "photos": f"{home}/bdsp_dialga",
        }
    d = f"{home}/bdsp_{name}"
    return {
        "dir": d,
        "count": f"{d}/reset_count.txt",
        "base": f"{d}/baseline.json",
        "log": f"{d}/detect_log.csv",
        "shots": f"{d}/shots",
        "photos": f"{d}/encounters",
    }
