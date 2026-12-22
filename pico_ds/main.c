// PicoDS: 초판 DS 기판의 LCD 신호를 직접 읽어 USB(가상 시리얼)로 보내고,
//         서버 명령으로 버튼(오픈 드레인)도 누르는 Raspberry Pi Pico 펌웨어.
//
// 배선 (GPIO 번호)
//   0~8   LDB3 LDB4 LDB5 LDG3 LDG4 LDG5 LDR3 LDR4 LDR5   (색마다 위 3비트)
//   9     SPL1  (가로 동기)
//   10    GSP1  (세로 동기)
//   11    DCLK1 (픽셀 클럭)
//   12~22, 26, 27  버튼: A B X Y L R START SELECT ↑ ↓ ← → POWER  (누를 때만 GND 로)
//   GND   DS GND
//
// 화면: 두 화면 모두 128x96 (가로·세로 1/2), 1픽셀 = 1바이트 RGB332.
// 서버 쪽 리더: capture_pico.py
//
// 명령 (한 줄 텍스트, \n 으로 끝)
//   S <n>     화면 보내기 시작 (n 프레임마다 한 장, 기본 2 = 30fps)
//   X         화면 보내기 멈춤
//   P <hex> <ms>   버튼 비트마스크를 ms 동안 누름 (비트 순서는 BTN_PINS)
//   C k=v ... 설정: lead(줄 앞 여분 클럭 0~7) delay(샘플 지연 0~31) swap(위/아래 바꿈)
//             ispl igsp(동기 신호 반전) vlead(화면 시작 뒤 버리는 줄 수) phase(v 단계 위상 us, 기본 4000)
//   Q         타이밍 스크립트 비우기
//   Q <us> <hex> <ms> [v]  스크립트에 한 단계 추가: 기준 시각 뒤 us 마이크로초에 버튼 마스크를 ms 동안 누름
//             (ms=0 이면 U 로 뗄 때까지 계속 누름). v 를 붙이면 그 시각 뒤 첫 화면 시작(GSP)에 맞춰
//             phase 마이크로초 뒤에 누름 → 게임 프레임과 위상이 항상 같다 (GSP 가 40ms 안에 없으면 그냥 누름)
//   G         지금을 기준 시각(0)으로 스크립트 실행. 단계마다 "#step i t=<us> f=<프레임> late=<us> sync=<0/1>",
//             다 끝나면 "#done"
//   A         스크립트 멈추고 스크립트가 누른 버튼 모두 뗌
//   U <hex>   계속 누르던 버튼 떼기 ("#up t=<us> f=<프레임>")
//   I         상태 한 줄 (#로 시작)
//   R         진단용 원시 캡처 (DSR1 묶음)
//   B         펌웨어 갱신 모드(BOOTSEL)로 재시작
//
// 보내는 데이터
//   화면: "DSF1" u16 seq, u8 w, u8 h, u8 fmt(1=RGB332), u8 flags, u16 0  + 위 화면 w*h + 아래 화면 w*h
//   원시: "DSR1" u32 개수, u32 샘플레이트(Hz)  + u16 * 개수 (비트 0~11 = GPIO0~11)
//   텍스트: '#' 로 시작해서 \n 으로 끝
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "pico/stdlib.h"
#include "pico/bootrom.h"
#include "hardware/pio.h"
#include "hardware/dma.h"
#include "hardware/irq.h"
#include "hardware/clocks.h"
#include "hardware/sync.h"
#include "tusb.h"

#include "ds_capture.pio.h"

#define PIN_DATA0 0
#define PIN_SPL 9
#define PIN_GSP 10
#define PIN_DCLK 11
#define NUM_DATA 9

#define NUM_BTN 13
static const uint BTN_PINS[NUM_BTN] = {12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 26, 27};

#define DS_W 256
#define DS_H 192
#define OUT_W (DS_W / 2)
#define OUT_H (DS_H / 2)
#define MAX_PAIRS (DS_W + 8)

#define SM_LINE 0
#define SM_VSYNC 1
#define SM_RAW 2

#define RAW_WORDS 16384     // 32768 샘플 (16비트) = 64KB
#define RAW_CLKDIV 2.0f     // 125MHz / 2명령 / 2 = 31.25MHz

// ------------------------------------------------------------ 설정
static struct {
    int lead, delay, swap, ispl, igsp, vlead, every, phase;
} cfg = {5, 2, 0, 0, 0, 0, 2, 4000};

// ------------------------------------------------------------ 캡처 상태
static PIO pio = pio0;
static uint off_line, off_vsync, off_raw;
static int dma_a, dma_b, dma_raw;
static uint32_t line_buf[2][MAX_PAIRS];
static uint8_t fb[2][2][OUT_W * OUT_H];     // [버퍼][0=위,1=아래]
static volatile int fb_write = 0, fb_ready = -1, sending = -1;
static volatile uint32_t line_idx = 0, lines_last = 0, frame_count = 0;
static volatile bool capturing = false;
static int pairs = DS_W + 5;

static bool streaming = false;
static uint16_t seq = 0;

static inline uint8_t to332(uint32_t s) {
    // s 비트: 0~2 파랑, 3~5 초록, 6~8 빨강 (각 색의 위 3비트)
    return (uint8_t)((((s >> 6) & 7) << 5) | (((s >> 3) & 7) << 2) | ((s >> 1) & 3));
}

static void process_line(const uint32_t *buf) {
    uint32_t li = line_idx++;
    int vis = (int)li - cfg.vlead;
    if (vis < 0 || vis >= DS_H || (vis & 1)) return;
    int row = vis >> 1;
    int wb = fb_write;
    uint8_t *top = fb[wb][0] + row * OUT_W;
    uint8_t *bot = fb[wb][1] + row * OUT_W;
    const uint32_t *src = buf + cfg.lead;
    if (!cfg.swap) {
        for (int x = 0; x < OUT_W; x++) {
            uint32_t w = src[2 * x];
            bot[x] = to332(w & 0x1FF);           // DCLK 올라갈 때 = 아래 화면
            top[x] = to332((w >> 16) & 0x1FF);   // 내려갈 때 = 위 화면
        }
    } else {
        for (int x = 0; x < OUT_W; x++) {
            uint32_t w = src[2 * x];
            top[x] = to332(w & 0x1FF);
            bot[x] = to332((w >> 16) & 0x1FF);
        }
    }
    if (vis == DS_H - 2) {
        // 마지막 짝수 줄 → 한 장 완성. 보내는 중인 버퍼가 아니면 바꿔 끼움
        if ((frame_count % (uint32_t)cfg.every) == 0 && fb_ready < 0 && sending != (wb ^ 1)) {
            fb_ready = wb;
            fb_write = wb ^ 1;
        }
    }
}

static void rearm(int ch, uint32_t *buf) {
    dma_channel_set_write_addr(ch, buf, false);
    dma_channel_set_trans_count(ch, pairs, false);
}

static void on_dma(void) {
    if (dma_channel_get_irq0_status(dma_a)) {
        dma_channel_acknowledge_irq0(dma_a);
        rearm(dma_a, line_buf[0]);
        process_line(line_buf[0]);
    }
    if (dma_channel_get_irq0_status(dma_b)) {
        dma_channel_acknowledge_irq0(dma_b);
        rearm(dma_b, line_buf[1]);
        process_line(line_buf[1]);
    }
}

// ------------------------------------------------------------ 타이밍 스크립트 (RNG 매크로)
#define MAX_STEPS 32
#define SYNC_GIVEUP_US 40000
enum { ST_PENDING, ST_ARMED, ST_DONE };
typedef struct {
    uint64_t at;            // 기준 뒤 us
    uint32_t mask, hold;    // hold us (0 = U 까지)
    bool sync;
    volatile uint8_t state;
    uint64_t fire;          // ARMED: 누를 시각 (절대 us)
    uint64_t done_t;        // 실제 누른 시각 (기준 뒤 us)
    int32_t done_f;         // 기준 뒤 화면 수
    bool synced, reported;
} step_t;
static step_t steps[MAX_STEPS];
static int nsteps = 0;
static volatile bool script_run = false, script_done_reported = true;
static uint64_t anchor_us = 0;
static uint32_t anchor_frame = 0;
static uint64_t hold_until[NUM_BTN];      // 스크립트가 누른 버튼 뗄 시각 (0=안 누름, UINT64_MAX=U 까지)
static repeating_timer_t script_timer;
static volatile uint64_t last_vsync_us = 0;
static volatile uint32_t vsync_period_us = 0;

static void step_fire(step_t *st, uint64_t now, bool synced) {
    for (int i = 0; i < NUM_BTN; i++) {
        if (!(st->mask & (1u << i))) continue;
        gpio_set_dir(BTN_PINS[i], GPIO_OUT);
        hold_until[i] = st->hold ? now + st->hold : UINT64_MAX;
    }
    st->done_t = now - anchor_us;
    st->done_f = (int32_t)(frame_count - anchor_frame);
    st->synced = synced;
    st->state = ST_DONE;
}

static bool script_tick(repeating_timer_t *t) {
    (void)t;
    uint64_t now = time_us_64();
    for (int i = 0; i < NUM_BTN; i++) {
        if (hold_until[i] && hold_until[i] != UINT64_MAX && now >= hold_until[i]) {
            gpio_set_dir(BTN_PINS[i], GPIO_IN);
            hold_until[i] = 0;
        }
    }
    if (!script_run) return true;
    bool all = true;
    for (int k = 0; k < nsteps; k++) {
        step_t *st = &steps[k];
        if (st->state == ST_PENDING) {
            uint64_t due = anchor_us + st->at;
            if (!st->sync && now >= due) step_fire(st, now, false);
            else if (st->sync && now >= due + SYNC_GIVEUP_US) step_fire(st, now, false);
        } else if (st->state == ST_ARMED && now >= st->fire) {
            step_fire(st, now, true);
        }
        if (st->state != ST_DONE) all = false;
    }
    if (all) script_run = false;
    return true;
}

static void on_vsync(void) {
    pio_interrupt_clear(pio, 0);
    lines_last = line_idx;
    line_idx = 0;
    frame_count++;
    uint64_t now = time_us_64();
    if (last_vsync_us) vsync_period_us = (uint32_t)(now - last_vsync_us);
    last_vsync_us = now;
    if (!script_run) return;
    for (int k = 0; k < nsteps; k++) {
        step_t *st = &steps[k];
        if (st->state == ST_PENDING && st->sync && now >= anchor_us + st->at) {
            st->fire = now + (uint64_t)cfg.phase;
            st->state = ST_ARMED;
        }
    }
}

static void script_release_all(void) {
    for (int i = 0; i < NUM_BTN; i++) {
        if (hold_until[i]) {
            gpio_set_dir(BTN_PINS[i], GPIO_IN);
            hold_until[i] = 0;
        }
    }
}

static void setup_dma_channel(int ch, int other, uint32_t *buf) {
    dma_channel_config c = dma_channel_get_default_config(ch);
    channel_config_set_transfer_data_size(&c, DMA_SIZE_32);
    channel_config_set_read_increment(&c, false);
    channel_config_set_write_increment(&c, true);
    channel_config_set_dreq(&c, pio_get_dreq(pio, SM_LINE, false));
    channel_config_set_chain_to(&c, other);
    dma_channel_configure(ch, &c, buf, &pio->rxf[SM_LINE], pairs, false);
    dma_channel_set_irq0_enabled(ch, true);
}

static void apply_sync_inversion(void) {
    gpio_set_inover(PIN_SPL, cfg.ispl ? GPIO_OVERRIDE_INVERT : GPIO_OVERRIDE_NORMAL);
    gpio_set_inover(PIN_GSP, cfg.igsp ? GPIO_OVERRIDE_INVERT : GPIO_OVERRIDE_NORMAL);
}

static void capture_stop(void) {
    if (!capturing) return;
    pio_sm_set_enabled(pio, SM_LINE, false);
    pio_sm_set_enabled(pio, SM_VSYNC, false);
    dma_channel_set_irq0_enabled(dma_a, false);
    dma_channel_set_irq0_enabled(dma_b, false);
    dma_channel_abort(dma_a);
    dma_channel_abort(dma_b);
    dma_channel_acknowledge_irq0(dma_a);
    dma_channel_acknowledge_irq0(dma_b);
    capturing = false;
}

static void capture_start(void) {
    capture_stop();
    pairs = DS_W + cfg.lead;
    apply_sync_inversion();

    // 샘플 지연을 프로그램에 직접 써 넣는다
    pio->instr_mem[off_line + ds_line_offset_wait_rise] =
        pio_encode_wait_gpio(true, PIN_DCLK) | pio_encode_delay(cfg.delay);
    pio->instr_mem[off_line + ds_line_offset_wait_fall] =
        pio_encode_wait_gpio(false, PIN_DCLK) | pio_encode_delay(cfg.delay);

    pio_sm_config c = ds_line_program_get_default_config(off_line);
    sm_config_set_in_pins(&c, PIN_DATA0);
    sm_config_set_in_shift(&c, true, true, 32);
    pio_sm_init(pio, SM_LINE, off_line, &c);
    pio_sm_clear_fifos(pio, SM_LINE);
    pio_sm_put(pio, SM_LINE, (uint32_t)(pairs - 1));
    pio_sm_exec(pio, SM_LINE, pio_encode_pull(false, false));

    pio_sm_config v = ds_vsync_program_get_default_config(off_vsync);
    pio_sm_init(pio, SM_VSYNC, off_vsync, &v);

    line_idx = 0;
    setup_dma_channel(dma_a, dma_b, line_buf[0]);
    setup_dma_channel(dma_b, dma_a, line_buf[1]);
    dma_channel_start(dma_a);

    pio_set_sm_mask_enabled(pio, (1u << SM_LINE) | (1u << SM_VSYNC), true);
    capturing = true;
}

// ------------------------------------------------------------ USB
static void buttons_service(void);

static void usb_write_all(const void *data, size_t n) {
    const uint8_t *p = (const uint8_t *)data;
    absolute_time_t give_up = make_timeout_time_ms(500);
    while (n) {
        if (!tud_cdc_connected() || time_reached(give_up)) return;
        uint32_t avail = tud_cdc_write_available();
        if (avail) {
            uint32_t k = tud_cdc_write(p, n < avail ? n : avail);
            p += k;
            n -= k;
            give_up = make_timeout_time_ms(500);
        }
        tud_cdc_write_flush();
        tud_task();
        buttons_service();
    }
}

static void say(const char *fmt, ...) {
    char s[200];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(s, sizeof(s), fmt, ap);
    va_end(ap);
    if (n > 0) usb_write_all(s, (size_t)(n < (int)sizeof(s) ? n : (int)sizeof(s) - 1));
}

static void send_frame(int b) {
    uint8_t hdr[12] = {'D', 'S', 'F', '1', (uint8_t)(seq & 0xFF), (uint8_t)(seq >> 8),
                       OUT_W, OUT_H, 1, 0, 0, 0};
    seq++;
    usb_write_all(hdr, sizeof(hdr));
    usb_write_all(fb[b][0], OUT_W * OUT_H);
    usb_write_all(fb[b][1], OUT_W * OUT_H);
}

// ------------------------------------------------------------ 원시 캡처 (진단)
static uint32_t raw_buf[RAW_WORDS];

static void raw_capture(void) {
    bool was = capturing;
    capture_stop();
    apply_sync_inversion();
    pio_sm_config c = ds_raw_program_get_default_config(off_raw);
    sm_config_set_in_pins(&c, PIN_DATA0);
    sm_config_set_in_shift(&c, true, true, 32);
    sm_config_set_fifo_join(&c, PIO_FIFO_JOIN_RX);
    sm_config_set_clkdiv(&c, RAW_CLKDIV);
    pio_sm_init(pio, SM_RAW, off_raw, &c);
    pio_sm_clear_fifos(pio, SM_RAW);

    dma_channel_config d = dma_channel_get_default_config(dma_raw);
    channel_config_set_transfer_data_size(&d, DMA_SIZE_32);
    channel_config_set_read_increment(&d, false);
    channel_config_set_write_increment(&d, true);
    channel_config_set_dreq(&d, pio_get_dreq(pio, SM_RAW, false));
    dma_channel_configure(dma_raw, &d, raw_buf, &pio->rxf[SM_RAW], RAW_WORDS, true);
    pio_sm_set_enabled(pio, SM_RAW, true);

    absolute_time_t until = make_timeout_time_ms(300);
    while (dma_channel_is_busy(dma_raw) && !time_reached(until)) tud_task();
    bool ok = !dma_channel_is_busy(dma_raw);
    dma_channel_abort(dma_raw);
    pio_sm_set_enabled(pio, SM_RAW, false);

    if (!ok) {
        say("#raw timeout (GSP 신호 없음? DS 전원·배선 확인)\n");
    } else {
        uint32_t n = RAW_WORDS * 2;
        uint32_t rate = (uint32_t)(clock_get_hz(clk_sys) / 2 / RAW_CLKDIV);
        uint8_t hdr[12] = {'D', 'S', 'R', '1',
                           (uint8_t)n, (uint8_t)(n >> 8), (uint8_t)(n >> 16), (uint8_t)(n >> 24),
                           (uint8_t)rate, (uint8_t)(rate >> 8), (uint8_t)(rate >> 16), (uint8_t)(rate >> 24)};
        usb_write_all(hdr, sizeof(hdr));
        usb_write_all(raw_buf, sizeof(raw_buf));
    }
    if (was) capture_start();
}

// ------------------------------------------------------------ 버튼 (오픈 드레인)
static absolute_time_t btn_release[NUM_BTN];
static bool btn_down[NUM_BTN];

static void buttons_init(void) {
    for (int i = 0; i < NUM_BTN; i++) {
        gpio_init(BTN_PINS[i]);
        gpio_disable_pulls(BTN_PINS[i]);
        gpio_put(BTN_PINS[i], 0);           // 출력으로 바꾸면 바로 LOW
        gpio_set_dir(BTN_PINS[i], GPIO_IN); // 평소엔 입력 = 연결 끊김
        btn_down[i] = false;
    }
}

static void buttons_press(uint32_t mask, uint32_t ms) {
    if (ms > 5000) ms = 5000;
    for (int i = 0; i < NUM_BTN; i++) {
        if (!(mask & (1u << i))) continue;
        btn_release[i] = make_timeout_time_ms(ms);
        btn_down[i] = true;
        gpio_set_dir(BTN_PINS[i], GPIO_OUT);
    }
}

static void buttons_service(void) {
    for (int i = 0; i < NUM_BTN; i++) {
        if (btn_down[i] && time_reached(btn_release[i])) {
            btn_down[i] = false;
            if (hold_until[i]) continue;      // 스크립트가 누르고 있는 버튼은 그대로
            gpio_set_dir(BTN_PINS[i], GPIO_IN);
        }
    }
}

// ------------------------------------------------------------ 명령
static int clampi(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

static void handle_command(char *s) {
    switch (s[0]) {
    case 'S':
        cfg.every = clampi(s[1] ? atoi(s + 1) : 2, 1, 10);
        streaming = true;
        if (!capturing) capture_start();
        say("#ok stream every=%d\n", cfg.every);
        break;
    case 'X':
        streaming = false;
        say("#ok stop\n");
        break;
    case 'P': {
        char *end;
        uint32_t mask = strtoul(s + 1, &end, 16);
        uint32_t ms = strtoul(end, NULL, 10);
        buttons_press(mask, ms ? ms : 100);
        break;   // 버튼은 응답 없음 (빠르게)
    }
    case 'C': {
        char *tok = strtok(s + 1, " ");
        while (tok) {
            char *eq = strchr(tok, '=');
            if (eq) {
                *eq = 0;
                int v = atoi(eq + 1);
                if (!strcmp(tok, "lead")) cfg.lead = clampi(v, 0, MAX_PAIRS - DS_W);
                else if (!strcmp(tok, "delay")) cfg.delay = clampi(v, 0, 31);
                else if (!strcmp(tok, "swap")) cfg.swap = v ? 1 : 0;
                else if (!strcmp(tok, "ispl")) cfg.ispl = v ? 1 : 0;
                else if (!strcmp(tok, "igsp")) cfg.igsp = v ? 1 : 0;
                else if (!strcmp(tok, "vlead")) cfg.vlead = clampi(v, 0, 8);
                else if (!strcmp(tok, "phase")) cfg.phase = clampi(v, 0, 16000);
            }
            tok = strtok(NULL, " ");
        }
        capture_start();
        say("#ok config\n");
        break;
    }
    case 'Q': {
        char *p = s + 1;
        while (*p == ' ') p++;
        if (!*p) {
            if (script_run) { say("#err running\n"); break; }
            nsteps = 0;
            say("#ok clear\n");
            break;
        }
        if (script_run || nsteps >= MAX_STEPS) { say("#err steps\n"); break; }
        char *end;
        step_t *st = &steps[nsteps];
        st->at = strtoull(p, &end, 10);
        st->mask = strtoul(end, &end, 16);
        st->hold = (uint32_t)strtoul(end, &end, 10) * 1000u;
        while (*end == ' ') end++;
        st->sync = (*end == 'v');
        st->state = ST_PENDING;
        st->reported = false;
        nsteps++;
        say("#ok step %d\n", nsteps - 1);
        break;
    }
    case 'G': {
        if (!nsteps) { say("#err empty\n"); break; }
        uint32_t irq = save_and_disable_interrupts();
        for (int k = 0; k < nsteps; k++) { steps[k].state = ST_PENDING; steps[k].reported = false; }
        anchor_us = time_us_64();
        anchor_frame = frame_count;
        script_done_reported = false;
        script_run = true;
        restore_interrupts(irq);
        say("#go n=%d\n", nsteps);
        break;
    }
    case 'A':
        script_run = false;
        script_done_reported = true;
        script_release_all();
        say("#ok abort\n");
        break;
    case 'U': {
        uint32_t mask = strtoul(s + 1, NULL, 16);
        uint64_t now = time_us_64();
        for (int i = 0; i < NUM_BTN; i++) {
            if ((mask & (1u << i)) && hold_until[i]) {
                gpio_set_dir(BTN_PINS[i], GPIO_IN);
                hold_until[i] = 0;
            }
        }
        say("#up t=%llu f=%ld\n", (unsigned long long)(now - anchor_us),
            (long)(frame_count - anchor_frame));
        break;
    }
    case 'I':
        say("#picods v2 lead=%d delay=%d swap=%d ispl=%d igsp=%d vlead=%d every=%d phase=%d "
            "frames=%lu lines=%lu stream=%d period=%lu script=%d\n",
            cfg.lead, cfg.delay, cfg.swap, cfg.ispl, cfg.igsp, cfg.vlead, cfg.every, cfg.phase,
            (unsigned long)frame_count, (unsigned long)lines_last, streaming ? 1 : 0,
            (unsigned long)vsync_period_us, script_run ? 1 : 0);
        break;
    case 'R':
        raw_capture();
        break;
    case 'B':
        reset_usb_boot(0, 0);
        break;
    default:
        break;
    }
}

static void script_report(void) {
    for (int k = 0; k < nsteps; k++) {
        step_t *st = &steps[k];
        if (st->state == ST_DONE && !st->reported) {
            st->reported = true;
            long late = (long)((int64_t)st->done_t - (int64_t)st->at);
            say("#step %d t=%llu f=%ld late=%ld sync=%d\n", k, (unsigned long long)st->done_t,
                (long)st->done_f, late, st->synced ? 1 : 0);
        }
    }
    if (!script_run && !script_done_reported) {
        bool all = true;
        for (int k = 0; k < nsteps; k++) if (!steps[k].reported) all = false;
        if (all) {
            script_done_reported = true;
            say("#done\n");
        }
    }
}

static char cmd[96];
static int cmd_len = 0;

static void poll_commands(void) {
    while (tud_cdc_available()) {
        int ch = tud_cdc_read_char();
        if (ch < 0) break;
        if (ch == '\n' || ch == '\r') {
            if (cmd_len) {
                cmd[cmd_len] = 0;
                handle_command(cmd);
                cmd_len = 0;
            }
        } else if (cmd_len < (int)sizeof(cmd) - 1) {
            cmd[cmd_len++] = (char)ch;
        }
    }
}

// ------------------------------------------------------------ main
int main(void) {
    tusb_init();
    buttons_init();

    for (int i = 0; i < NUM_DATA; i++) {
        gpio_init(PIN_DATA0 + i);
        gpio_disable_pulls(PIN_DATA0 + i);
    }
    const uint sync_pins[] = {PIN_SPL, PIN_GSP, PIN_DCLK};
    for (int i = 0; i < 3; i++) {
        gpio_init(sync_pins[i]);
        gpio_disable_pulls(sync_pins[i]);
    }

    off_line = pio_add_program(pio, &ds_line_program);
    off_vsync = pio_add_program(pio, &ds_vsync_program);
    off_raw = pio_add_program(pio, &ds_raw_program);
    pio_sm_claim(pio, SM_LINE);
    pio_sm_claim(pio, SM_VSYNC);
    pio_sm_claim(pio, SM_RAW);
    dma_a = dma_claim_unused_channel(true);
    dma_b = dma_claim_unused_channel(true);
    dma_raw = dma_claim_unused_channel(true);

    irq_set_exclusive_handler(DMA_IRQ_0, on_dma);
    irq_set_enabled(DMA_IRQ_0, true);
    pio_set_irq0_source_enabled(pio, pis_interrupt0, true);
    irq_set_exclusive_handler(PIO0_IRQ_0, on_vsync);
    irq_set_enabled(PIO0_IRQ_0, true);

    capture_start();
    add_repeating_timer_us(-250, script_tick, NULL, &script_timer);

    while (true) {
        tud_task();
        poll_commands();
        buttons_service();
        script_report();
        if (!tud_cdc_connected()) streaming = false;
        int r = fb_ready;
        if (r >= 0) {
            sending = r;
            fb_ready = -1;
            if (streaming) send_frame(r);
            sending = -1;
        }
    }
}
