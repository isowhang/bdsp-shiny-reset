#!/usr/bin/env python3
"""3DS/DS/GBA 공통 부품 오프라인 검증 (캡처보드·버튼 장치 없이 실행)
실행:  python3 tests/test_handheld.py   (numpy, opencv-python 필요)"""
import json
import os
import subprocess
import sys
import tempfile
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import bdsp_targets  # noqa: E402
import capture_3ds as c3  # noqa: E402
import handheld_pad  # noqa: E402
import platforms  # noqa: E402

results = []


def _raises(fn):
    try:
        fn()
        return False
    except Exception:
        return True


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


def synth_raw(top, bot):
    """3DS 화면 두 장(RGB, 240xW) → 캡처보드가 보내는 순서의 원시 바이트"""
    # 화면 세로줄 x 는 아래→위 순서 240픽셀
    tcols = [top[::-1, x] for x in range(c3.TOP_W)]
    bcols = [bot[::-1, x] for x in range(c3.BOT_W)]
    cols = tcols[:80]
    for i in range(c3.BOT_W):
        cols.append(bcols[i])
        cols.append(tcols[80 + i])
    raw = np.stack(cols).astype(np.uint8).tobytes()
    return raw + bytes(c3.AUDIO_SIZE)


rng = np.random.default_rng(1)
top = rng.integers(0, 256, (240, 400, 3), dtype=np.uint8)
bot = rng.integers(0, 256, (240, 320, 3), dtype=np.uint8)
t2, b2 = c3.decode_frame(synth_raw(top, bot))
check("N3DSXL 프레임 → 위 화면 복원", np.array_equal(t2, top[:, :, ::-1]), str(t2.shape))
check("N3DSXL 프레임 → 아래 화면 복원", np.array_equal(b2, bot[:, :, ::-1]), str(b2.shape))
check("한 번에 읽는 크기", c3.VIDEO_SIZE < c3.MAX_VALID < c3.CAPTURE_SIZE,
      f"{c3.CAPTURE_SIZE} bytes")

both = c3.compose(t2, b2)
check("위아래 합친 미리보기 400x480", both.shape == (480, 400, 3))

raw = {"top": t2, "bottom": b2}
ds_top = platforms.crop(raw, "ds", "top")
ds_bot = platforms.crop(raw, "ds", "bottom")
gba = platforms.crop(raw, "gba", "top")
check("DS 화면 자르기 256x192", ds_top.shape[:2] == (192, 256) and ds_bot.shape[:2] == (192, 256))
check("GBA 화면 자르기 240x160", gba.shape[:2] == (160, 240))
check("3DS 화면은 그대로", platforms.crop(raw, "3ds", "top").shape[:2] == (240, 400))

check("기존 대상은 모두 스위치",
      all(platforms.of_target(p) == "switch" for p in bdsp_targets.TARGETS.values()))
check("모든 대상의 플랫폼이 등록돼 있음",
      all(platforms.of_target(p) in platforms.PLATFORMS for p in bdsp_targets.TARGETS.values()))

# 버튼 장치 서버를 dry-run 으로 띄우고 컨트롤러로 눌러 본다
with tempfile.TemporaryDirectory() as home:
    with open(os.path.join(home, "bdsp_pad_token.txt"), "w") as f:
        f.write("testtoken")
    with open(os.path.join(home, "pad_gba.json"), "w") as f:
        json.dump({"url": "http://127.0.0.1:18091"}, f)
    env = dict(os.environ, HOME=home, PAD_PORT="18091", SUDO_USER="")
    srv = subprocess.Popen([sys.executable, os.path.join(ROOT, "handheld_pad_server.py"),
                            "--dry-run"], env=env, stdout=subprocess.PIPE, text=True)
    try:
        ctl = handheld_pad.open_controller("gba", home)
        for _ in range(50):
            if ctl.state() == "connected":
                break
            time.sleep(0.1)
        check("버튼 장치 서버 연결", ctl.state() == "connected")
        ctl.press("A", 0.05)
        ctl.press("PLUS", 0.05)          # 스위치 이름 → START
        ctl.press_many(["A", "B", "START", "SELECT"], 0.05)   # GBA 소프트 리셋
        try:
            ctl.press("X")
            check("GBA에 없는 버튼 거절", False)
        except handheld_pad.bdsp_pad.PadError:
            check("GBA에 없는 버튼 거절", True)
        bad = handheld_pad.HandheldController("gba", "http://127.0.0.1:18091", "wrong")
        check("토큰 틀리면 거절", bad.state() == "unreachable")
    finally:
        srv.terminate()
        out = srv.communicate(timeout=5)[0]
    check("누른 버튼 기록", "누름: A + B + START + SELECT" in out and "누름: START" in out)


# ---------------- 구형 3DS 보드: 앞 400줄 위, 뒤 320줄 아래
cols = [top[::-1, x] for x in range(400)] + [bot[::-1, x] for x in range(320)]
raw_o3 = np.stack(cols).astype(np.uint8).tobytes()
t3, b3 = c3.decode_old3ds(raw_o3)
check("구형 3DS 프레임 복원", np.array_equal(t3, top[:, :, ::-1]) and np.array_equal(b3, bot[:, :, ::-1]))

# ---------------- DS 보드: 픽셀마다 (아래, 위) RGB565 (하위 비트 R)
def to565(img):
    r, g, b = (img[..., 0] >> 3).astype(np.uint16), (img[..., 1] >> 2).astype(np.uint16), (img[..., 2] >> 3).astype(np.uint16)
    return r | (g << 5) | (b << 11)
dtop = rng.integers(0, 256, (192, 256, 3), dtype=np.uint8)
dbot = rng.integers(0, 256, (192, 256, 3), dtype=np.uint8)
buf = np.stack([to565(dbot), to565(dtop)], axis=-1).astype("<u2").tobytes()
dt, db = c3.decode_oldds(buf)
exp_t = c3._rgb565_to_bgr(to565(dtop))
check("DS 프레임 복원", np.array_equal(dt, exp_t) and dt.shape == (192, 256, 3))
check("DS 색 변환 (빨강)", tuple(c3._rgb565_to_bgr(np.array([[0x1F]], np.uint16))[0, 0]) == (0, 0, 255))
# 반 줄 하나(2번)가 빠진 프레임 → 0번 반 줄로 채움
flags = bytearray([0xFF] * 48); flags[0] &= ~(1 << 2)
half = 128
src = np.frombuffer(buf, "<u2").reshape(-1, 2)
part = np.concatenate([src[:2 * half], src[3 * half:]]).astype("<u2").tobytes()
pt, pb = c3.decode_oldds(part, bytes(flags))
check("DS 일부 프레임 보정", np.array_equal(pt[1, :128], pt[0, :128]) and np.array_equal(pt[2:], exp_t[2:]))
check("DS 보드 화면은 자르지 않음", platforms.crop({"top": dt, "bottom": db}, "ds", "top").shape[:2] == (192, 256))
check("DS 보드의 GBA 화면 240x160", platforms.crop({"top": dt, "bottom": db}, "gba", "top").shape[:2] == (160, 240))

# ---------------- USB 무선 송신기 (가짜 시리얼 = pty)
import pty  # noqa: E402
import usb_tx  # noqa: E402
master, slave = pty.openpty()
with tempfile.TemporaryDirectory() as home:
    with open(os.path.join(home, "pad_ds.json"), "w") as f:
        json.dump({"usb_tx": os.ttyname(slave)}, f)
    ctl = handheld_pad.open_controller("ds", home)
    check("USB 송신기 설정 → UsbTxController", isinstance(ctl, usb_tx.UsbTxController))
    ctl.press_many(["L", "R", "START", "SELECT"], 0.05)
    ctl.press("X", 0.05)
    time.sleep(0.1)
    got = os.read(master, 100)
    ctl.close()
check("USB 송신기 패킷", got == bytes([0x54, 0x03, 0xC0, 0x54, 0, 0, 0x54, 0x04, 0, 0x54, 0, 0]), got.hex())
check("GBA 에 X 거절 (USB 송신기)",
      not _raises(lambda: None) and _raises(lambda: usb_tx.UsbTxController("gba", "/nonexistent").press("X")))

# ---------------- GPIO open_drain (gpiozero 가짜 핀)
try:
    from gpiozero import Device
    from gpiozero.pins.mock import MockFactory
    Device.pin_factory = MockFactory()
    import handheld_pad_server as hs  # noqa: E402
    g = hs.GpioPins({"A": 17, "B": 27}, True, "open_drain")
    pin = Device.pin_factory.pin(17)
    idle = pin.function
    g.set(["A"], True)
    pressed = (pin.function, pin.state)
    g.set(["A"], False)
    after = pin.function
    check("기판 직접 배선: 평소 입력, 누르면 LOW, 떼면 입력",
          idle == "input" and pressed == ("output", 0) and after == "input", f"{idle} {pressed} {after}")
    g.close()
except ImportError:
    print("SKIP  gpiozero 없음 (open_drain 검사 건너뜀)")

# ---------------- PicoDS (직접 만든 초판 DS 캡처)
import select  # noqa: E402
import struct  # noqa: E402
import tty  # noqa: E402
import threading  # noqa: E402
import capture_pico  # noqa: E402

pw, ph = 128, 96
ptop = np.random.default_rng(1).integers(0, 256, (ph, pw), np.uint8)
pbot = np.random.default_rng(2).integers(0, 256, (ph, pw), np.uint8)


def pico_frame(seq):
    return b"DSF1" + struct.pack("<HBBBBH", seq, pw, ph, 1, 0, 0) + ptop.tobytes() + pbot.tobytes()


raw_s = np.arange(100, dtype="<u2")
stream = (b"\x00junk#" + b"#ok config\n" + pico_frame(7) + b"#picods v1 lines=195\n"
          + b"DSR1" + struct.pack("<II", 100, 31250000) + raw_s.tobytes() + pico_frame(8))
pp = capture_pico.Parser()
evs = []
for i in range(0, len(stream), 777):          # 조각내서 넣기
    evs += pp.feed(stream[i:i + 777])
kinds = [e[0] for e in evs]
check("PicoDS 스트림 분리 (쓰레기·텍스트·화면·원시)",
      kinds == ["text", "frame", "text", "raw", "frame"] and evs[0][1] == "ok config"
      and evs[1][1] == 7 and evs[4][1] == 8 and np.array_equal(evs[3][2], raw_s), str(kinds))
exp = capture_pico.rgb332_to_bgr(ptop.tobytes(), pw, ph)
check("PicoDS RGB332 → BGR", np.array_equal(evs[1][2], exp) and exp.shape == (ph, pw, 3)
      and tuple(capture_pico.rgb332_to_bgr(bytes([0xFF]), 1, 1)[0, 0]) == (255, 255, 255)
      and tuple(capture_pico.rgb332_to_bgr(bytes([0xE0]), 1, 1)[0, 0]) == (0, 0, 255))
up = capture_pico.upscale(exp)
check("PicoDS 확대 → DS 크기 → 플랫폼 ds 로 인식",
      up.shape == (192, 256, 3) and platforms.source_kind(up) == "ds"
      and np.array_equal(up[::2, ::2], exp))

# 가짜 Pico (pty): 명령을 받아 기록하고 S 를 받으면 화면을 보냄
pm, ps = pty.openpty()
tty.setraw(pm)
got_cmds = []


def fake_pico():
    buf = b""
    end = time.time() + 3
    while time.time() < end:
        r, _, _ = select.select([pm], [], [], 0.05)
        if not r:
            continue
        buf += os.read(pm, 1000)
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            got_cmds.append(line.decode())
            if line.startswith(b"C"):
                os.write(pm, b"#ok config\n")
            if line.startswith(b"S"):
                os.write(pm, pico_frame(1))
            if line == b"X":
                return


th = threading.Thread(target=fake_pico, daemon=True)
th.start()
ppath = os.ttyname(ps)
cap = capture_pico.PicoDS(ppath, {"lead": 4, "swap": 1}, every=3).open()
fr = cap.read(2000)
ctl = capture_pico.PicoController("ds", ppath)
ctl.press_many(["A", "RIGHT"], 0.05)
ctl.press("POWER", 0.02)
cap.close()
th.join(2)
check("PicoDS 화면 읽기 (가짜 장치)", fr is not None and fr[0].shape == (192, 256, 3)
      and np.array_equal(fr[1][::2, ::2], capture_pico.rgb332_to_bgr(pbot.tobytes(), pw, ph)))
check("PicoDS 명령 (설정·시작·버튼·멈춤)",
      got_cmds == ["C lead=4 swap=1", "S 3", "P 801 50", "P 1000 20", "X"], str(got_cmds))
check("PicoDS GBA 에 X 거절",
      _raises(lambda: capture_pico.PicoController("gba", ppath).press("X")))

# 원시 캡처 분석: DCLK 5MHz, SPL LOW 활성 짧은 펄스, GSP HIGH 활성
rate = 31_250_000
n = 20000
t = np.arange(n)
dclk = ((t * 2 * 5_000_000 // rate) & 1).astype(np.uint16)
line_len = int(rate * 270 / 5_000_000)
spl = np.where((t % line_len) < 20, 0, 1).astype(np.uint16)
gsp = np.where(t < 30, 1, 0).astype(np.uint16)
samples = (dclk << 11) | (gsp << 10) | (spl << 9) | ((t >> 3) & 1).astype(np.uint16)
an = capture_pico.analyze_raw(samples, rate)
check("PicoDS 원시 분석 (극성·클럭·줄 길이)",
      an["ispl"] == 1 and an["igsp"] == 0 and abs(an["dclk_hz"] - 5e6) < 3e5
      and abs(an.get("dclk_per_line", 0) - 270) <= 2 and an["dead_data"] == list(range(1, 9)),
      capture_pico.format_analysis(an))

print(f"\n{sum(results)}/{len(results)} PASS")
sys.exit(0 if all(results) else 1)
