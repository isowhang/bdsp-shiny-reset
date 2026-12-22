#!/usr/bin/env python3
"""기기 하나의 매크로 실행기 (systemd 템플릿 bdsp-macro@<기기 id> 가 실행).

BDSP_MACHINE=<기기 id> 로 ~/bdsp_machines.json 에서 기기를 찾아 게임기 종류에 맞는 매크로를 켠다.
  switch → bdsp_reset.py (화면 인식 + Pi 컨트롤러)
  ds/3ds/gba → 아직 매크로 없음 (handheld.py 로 만들 예정)
"""
import os
import runpy
import sys

import machines

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = f"/home/{os.environ.get('SUDO_USER') or os.environ.get('USER') or ''}".rstrip("/")
if not os.path.isdir(HOME):
    HOME = os.path.expanduser("~")

mid = machines.current_id()
m = machines.get(HOME, mid)
if m is None:
    sys.exit(f"기기 목록(~/{machines.FILE_NAME})에 '{mid}' 가 없어요")
plat = m.get("platform", "switch")
if plat == "switch":
    sys.argv = [os.path.join(HERE, "bdsp_reset.py")]
    runpy.run_path(sys.argv[0], run_name="__main__")
else:
    # 휴대용 게임기 매크로 자리. 캡처는 handheld.Grabber(platform), 버튼은 handheld.open_controller(platform)
    sys.exit(f"{m['label']} ({plat}) 매크로는 아직 없어요")
