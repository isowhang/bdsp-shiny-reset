#!/usr/bin/env python3
"""BDSP 리셋 카운터 + 실시간 캡처 화면 + 중단/재개/종료 + 이로치 알림
(7인치 800x480 터치스크린용)"""
import os
import time
import tkinter as tk

HOME = os.path.expanduser("~")
COUNT_FILE   = f"{HOME}/bdsp_reset_count.txt"
PAUSE_FILE   = f"{HOME}/bdsp_stop"
QUIT_FILE    = f"{HOME}/bdsp_quit"
STATE_FILE   = f"{HOME}/bdsp_state"
LOG_FILE     = f"{HOME}/bdsp_detect_log.csv"
PREVIEW_FILE = "/dev/shm/bdsp_preview.png"   # 매크로가 계속 덮어쓰는 화면

FONT = "NanumGothic"
SHINY_ODDS = 1 / 4096   # BDSP 기본 이로치 확률
CONFIRM_SEC = 3         # 두 번 누르기 확인 시간
PREVIEW_W, PREVIEW_H = 512, 288
PREVIEW_MS = 200        # 미리보기 갱신 간격 (밀리초)


def read_text(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except FileNotFoundError:
        return default


def read_count():
    try:
        return int(read_text(COUNT_FILE, "0"))
    except ValueError:
        return 0


def last_log_line():
    """판별 기록 파일의 마지막 줄만 읽기"""
    try:
        with open(LOG_FILE, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 300))
            lines = f.read().decode(errors="ignore").strip().splitlines()
        if not lines or lines[-1].startswith("count"):
            return None
        return lines[-1].split(",")
    except FileNotFoundError:
        return None


def touch(path):
    with open(path, "w") as f:
        f.write("1")


def remove(path):
    try:
        os.remove(path)
    except (FileNotFoundError, PermissionError):
        pass


# ----- 두 번 눌러야 실행되는 확인 로직 -----
confirm = {"action": None, "until": 0.0}


def confirmed(name):
    now = time.time()
    if confirm["action"] == name and now < confirm["until"]:
        confirm["action"] = None
        return True
    confirm["action"] = name
    confirm["until"] = now + CONFIRM_SEC
    return False


def is_confirming(name):
    return confirm["action"] == name and time.time() < confirm["until"]


# ----- 버튼 동작 -----
def on_pause():
    touch(PAUSE_FILE)


def on_resume():
    if confirmed("resume"):
        remove(PAUSE_FILE)


def on_quit():
    if not confirmed("quit"):
        return
    if read_text(STATE_FILE, "stopped") == "stopped":
        root.destroy()
    else:
        touch(QUIT_FILE)
        root.after(1500, root.destroy)


# ----- 화면 구성 -----
root = tk.Tk()
root.title("BDSP 리셋 카운터")
root.configure(bg="black")
root.attributes("-fullscreen", True)
root.bind("<Escape>", lambda e: root.destroy())

# 왼쪽: 캡처 화면 + 판별 정보
left = tk.Frame(root, bg="black")
left.pack(side="left", fill="both", padx=(8, 4), pady=8)

preview_box = tk.Frame(left, bg="#111111", width=PREVIEW_W, height=PREVIEW_H)
preview_box.pack()
preview_box.pack_propagate(False)   # 크기를 픽셀 단위로 고정
preview_lbl = tk.Label(preview_box, bg="#111111", fg="gray50", font=(FONT, 16),
                       text="캡처 화면 대기 중...")
preview_lbl.pack(fill="both", expand=True)
preview_img = {"img": None, "mtime": 0.0}

info_lbl = tk.Label(left, text="", fg="gray70", bg="black", font=(FONT, 13),
                    anchor="w", justify="left")
info_lbl.pack(fill="x", pady=(8, 0))
detect_lbl = tk.Label(left, text="", fg="gray60", bg="black", font=(FONT, 12),
                      anchor="w", justify="left", wraplength=PREVIEW_W)
detect_lbl.pack(fill="x", pady=(4, 0))

# 오른쪽: 횟수 + 상태 + 버튼
right = tk.Frame(root, bg="black")
right.pack(side="left", fill="both", expand=True, padx=(4, 8), pady=8)

top_lbl = tk.Label(right, text="리셋 횟수", fg="gray70", bg="black",
                   font=(FONT, 16))
top_lbl.pack(pady=(4, 0))
count_lbl = tk.Label(right, text="0", fg="white", bg="black",
                     font=(FONT, 44, "bold"))
count_lbl.pack(pady=(0, 4))
status_lbl = tk.Label(right, text="", fg="white", bg="black",
                      font=(FONT, 15, "bold"), wraplength=250, justify="center")
status_lbl.pack(fill="x", pady=(4, 8))

btn_frame = tk.Frame(right, bg="black")
btn_frame.pack(fill="both", expand=True)

btn_style = dict(font=(FONT, 20, "bold"), fg="white", relief="flat",
                 activeforeground="white")
pause_btn = tk.Button(btn_frame, text="■  중단", bg="#c62828",
                      activebackground="#8e0000", command=on_pause, **btn_style)
resume_btn = tk.Button(btn_frame, text="▶  재개", bg="#2e7d32",
                       activebackground="#1b5e20", command=on_resume, **btn_style)
quit_btn = tk.Button(btn_frame, text="✕  종료", bg="#555555",
                     activebackground="#333333", command=on_quit, **btn_style)

shown = {"buttons": None}


def show_buttons(*buttons):
    if shown["buttons"] == buttons:
        return
    for b in (pause_btn, resume_btn, quit_btn):
        b.pack_forget()
    for b in buttons:
        b.pack(fill="both", expand=True, pady=5, ipady=6)
    shown["buttons"] = buttons


def set_bg(color):
    for w in (root, left, right, top_lbl, count_lbl, info_lbl, detect_lbl,
              status_lbl, btn_frame):
        w.configure(bg=color)


# ----- 미리보기 갱신 -----
def update_preview():
    try:
        mtime = os.path.getmtime(PREVIEW_FILE)
        if mtime != preview_img["mtime"]:
            img = tk.PhotoImage(file=PREVIEW_FILE)
            preview_lbl.config(image=img, text="")
            preview_img["img"] = img        # 참조를 남겨야 화면에 유지됨
            preview_img["mtime"] = mtime
        elif time.time() - mtime > 3:
            preview_lbl.config(image="", text="캡처 화면 없음\n(매크로가 꺼져 있나요?)")
            preview_img["img"] = None
    except (FileNotFoundError, tk.TclError):
        pass   # 파일이 교체되는 순간이면 다음 차례에 다시 읽음
    root.after(PREVIEW_MS, update_preview)


# ----- 상태 갱신 -----
start_time = time.time()
start_count = read_count()
blink = {"on": False}


def update():
    # 횟수와 통계
    c = read_count()
    count_lbl.config(text=f"{c:,}")
    elapsed = time.time() - start_time
    h, rem = divmod(int(elapsed), 3600)
    m = rem // 60
    done = c - start_count
    chance = (1 - (1 - SHINY_ODDS) ** c) * 100
    text = f"경과 {h}시간 {m}분"
    if elapsed > 60 and done > 0:
        text += f"  ·  시간당 {done / (elapsed / 3600):.0f}회"
    text += f"  ·  누적 확률 {chance:.1f}%"
    info_lbl.config(text=text)

    # 마지막 판별 결과
    row = last_log_line()
    if row and len(row) >= 6 and row[2]:
        d2 = row[6] if len(row) >= 7 and row[6] else "-"
        detect_lbl.config(text=f"마지막 판별: {row[5]}  ·  등장 {row[2]}초"
                               f"  ·  다음 대사 {d2}초"
                               f"  ·  파랑 {row[3]}  청록 {row[4]}")
    elif row and len(row) >= 6:
        detect_lbl.config(text=f"마지막 판별: {row[5]}")

    # 상태에 따라 화면과 버튼 바꾸기
    state = read_text(STATE_FILE, "stopped")
    paused = os.path.exists(PAUSE_FILE)

    if state == "shiny":
        blink["on"] = not blink["on"]
        set_bg("#b8860b" if blink["on"] else "black")
        status_lbl.config(text="★ 이로치 의심! ★\n화면을 확인하세요",
                          fg="#ffeb3b")
        show_buttons(resume_btn, quit_btn)
    else:
        set_bg("black")
        if state == "check":
            status_lbl.config(text="화면 인식 실패\n게임 화면을 확인하세요",
                              fg="#ff9800")
            show_buttons(resume_btn, quit_btn)
        elif state == "connecting":
            status_lbl.config(text="스위치에\n자동 연결 중...", fg="#ffd54f")
            show_buttons(quit_btn)
        elif state == "pairing":
            status_lbl.config(text="새 연결 필요\n스위치에서 '그립/순서 변경'\n화면을 열어 주세요",
                              fg="#ffd54f")
            show_buttons(quit_btn)
        elif state == "reconnecting":
            status_lbl.config(text="연결이 끊겨\n다시 연결하는 중...",
                              fg="#ffd54f")
            show_buttons(pause_btn)
        elif state == "stopped":
            status_lbl.config(text="매크로 꺼짐", fg="gray60")
            show_buttons(quit_btn)
        elif paused or state == "paused":
            status_lbl.config(text="일시정지\n게임 화면 그대로 두세요",
                              fg="#ffd54f")
            show_buttons(resume_btn, quit_btn)
        else:
            status_lbl.config(text="실행 중\n화면 인식 켜짐", fg="#81c784")
            show_buttons(pause_btn)

    # 두 번 누르기 안내 문구
    resume_btn.config(text="한 번 더 누르면\n재개" if is_confirming("resume")
                      else "▶  재개")
    quit_btn.config(text="한 번 더 누르면\n종료" if is_confirming("quit")
                    else "✕  종료")

    root.after(400, update)


update()
update_preview()
root.mainloop()
