# PicoDS — 초판 DS 기판 화면 직접 캡처 + 버튼 + 전원

Raspberry Pi Pico(RP2040) 하나로 **초판 DS(NTR-001) 기판의 LCD 신호를 직접 읽어** 서버에 USB로 보내고,
같은 USB로 받은 명령으로 **버튼(전원 포함)을 누른다**. 서버 쪽은 `capture_pico.py`.

- 화면: 위·아래 두 화면 모두 **128x96, 색마다 3비트(RGB332)**, 30fps (서버가 256x192로 2배 확대)
  → 이로치 판별(색 비율, 대사 타이밍)에는 충분하고, 사진 화질은 낮다
- 버튼: 기판의 버튼 패드를 **누를 때만 GND로 당김**(오픈 드레인). 평소엔 연결이 끊긴 것과 같음
- **실기 미검증.** 아래 신호 이름·전압은 공개 자료(분해 사진, 포럼) 기준이라 반드시 측정 후 연결

## 준비물 (대략 2~3만원)
| 부품 | 비고 |
|---|---|
| Raspberry Pi Pico (또는 Pico H/W) | 약 6천원. Pico 2(RP2350)는 `-DPICO_BOARD=pico2` 로 다시 빌드해야 함 |
| 30AWG 에나멜/랩핑 선, 가는 인두 팁, 플럭스 | LCD 커넥터 핀 간격이 좁음 |
| (전압이 3.3V보다 낮으면) 레벨 변환 TXS0108E 2개 | 12선 |
| 벅 컨버터 5V→3.8V (MP1584 등) + 더미 배터리 | 배터리 대신 상시 전원 |
| 멀티미터 (가능하면 로직 분석기) | 전압·신호 확인 |

## 배선 (Pico GPIO 번호)
| GPIO | DS 쪽 | 설명 |
|---|---|---|
| 0, 1, 2 | LDB3, LDB4, LDB5 | 파랑 위 3비트 |
| 3, 4, 5 | LDG3, LDG4, LDG5 | 초록 위 3비트 |
| 6, 7, 8 | LDR3, LDR4, LDR5 | 빨강 위 3비트 |
| 9 | SPL (가로 동기) | 위 화면 쪽 신호 하나만 |
| 10 | GSP (세로 동기) | 〃 |
| 11 | DCLK1 (픽셀 클럭) | 올라갈 때 아래 화면, 내려갈 때 위 화면 픽셀 |
| 12 A, 13 B, 14 X, 15 Y, 16 L, 17 R | 버튼 패드의 **신호 쪽** | 패드 두 쪽 중 GND 아닌 쪽 (멀티미터로 GND 와 연결 안 된 쪽) |
| 18 START, 19 SELECT | 〃 | |
| 20 ↑, 21 ↓, 22 ←, 26 → | 〃 | |
| 27 POWER | 전원 스위치 신호 쪽 | 서버에서 `press("POWER", 0.5)` |
| GND (아무 GND 핀) | DS GND | **반드시 공통** (배터리 단자 − 등) |

- 색 데이터선 이름(LDR0~5 등)은 초판 DS 메인보드 LCD 커넥터 옆에 인쇄돼 있다. 두 화면이 같은 선을 같이 쓴다
- 선은 **짧게**(10cm 안팎), 데이터선 사이에 GND 선을 끼우면 좋다. 픽셀 클럭이 수 MHz 라 길면 지글거림
- **연결 전에 전압 측정**: DS 켠 상태에서 DCLK·SPL 의 평균 전압(멀티미터 DC)이 1.6V 근처면 3.3V 신호, 0.9V 근처면 1.8V 신호.
  3.3V 가 넘으면 Pico 가 망가지고, 1.8V 면 레벨 변환이 필요
- Pico 는 서버 USB 에서 전원을 받는다. DS 전원과 Pico 전원은 섞지 말 것 (GND 만 공통)

## 전원 고정 (배터리 없이)
1. 배터리를 빼고 배터리 단자에 벅 컨버터 출력 **3.8V**(＋/−)를 연결. 3.7V 리튬 배터리 대신 (5V 직접 금지)
2. 벅 입력은 5V USB 어댑터. 처음엔 멀티미터로 3.8V 맞춘 뒤 연결
3. 전원 스위치는 그대로 두고 GPIO27 로 눌러 켜고 끈다

## 펌웨어 설치
1. GitHub 릴리스 **`pico-ds-latest`** 의 `pico_ds.uf2` 를 받는다 (`pico_ds/` 를 push 하면 Actions 가 자동 빌드)
2. Pico 의 BOOTSEL 버튼을 누른 채 서버(또는 PC)에 USB 연결 → `RPI-RP2` 드라이브에 uf2 복사
3. 서버에서 `ls /dev/serial/by-id/ | grep PicoDS` 로 보이면 성공. 다음부턴 명령 `B` 로 갱신 모드 진입 가능
   (사용자 계정이 `dialout` 그룹이어야 열 수 있음 → `setup_3ds_capture.sh` 가 해 줌)

직접 빌드: `PICO_SDK_PATH=<pico-sdk 2.1.1> cmake -B build -S pico_ds && cmake --build build`

## 맞추기 (서버에서)
```bash
python3 tools/pico_ds_calibrate.py info      # frames 가 늘어나고 lines 가 195 안팎이면 동기 신호 OK
python3 tools/pico_ds_calibrate.py raw       # 극성(ispl/igsp)·클럭 확인 → 추천값 set
python3 tools/pico_ds_calibrate.py snap      # ~/pico_ds_snap.png
python3 tools/pico_ds_calibrate.py sweep lead    # 화면이 좌우로 밀리면 → 가장 반듯한 값 set
python3 tools/pico_ds_calibrate.py sweep delay   # 점이 지글거리면
python3 tools/pico_ds_calibrate.py set swap=1    # 위/아래 화면이 바뀌어 보이면
python3 tools/pico_ds_calibrate.py press A
```
설정은 `~/pico_ds.json` 에 저장되고 매크로(`handheld.Grabber`, `LOOPY_BOARD=pico`)가 연결할 때 보낸다.
버튼은 `~/pad_ds.json` 을 `{"pico": "auto"}` 로.

## 동작 원리
- PIO 상태 기계 하나가 SPL 마다 DCLK 의 올라감/내려감에서 9비트씩 읽어 (아래, 위) 픽셀 쌍을 32비트로 DMA
- 다른 상태 기계가 GSP 마다 인터럽트 → 줄 번호 초기화. 짝수 줄·짝수 픽셀만 남겨 128x96 두 장을 만든다
- 프레임 묶음: `"DSF1"` + seq(u16) + w + h + fmt(1) + flags + 0(u16) + 위 화면 + 아래 화면
- 진단: `R` 명령 → 31.25MHz 로 GPIO0~11 원시 기록 32768개 (`"DSR1"` 묶음)
