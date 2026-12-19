/* WHEELTEC C30D (STM32F407VET6, 4WD): wired drive firmware v1.
 *
 * Safe by default: motors brake at power-on and whenever no valid motion
 * command has arrived for CMD_TIMEOUT_MS. Independent watchdog resets the MCU
 * (which also boots stopped) if the main loop ever hangs.
 *
 * UART1 PA9/PA10 (USB) and USART2 PD5/PD6 (ESP32 on socket H3), both
 * 115200 8N1; output goes to both. ASCII lines terminated by \n or \r:
 *   V <left> <right>       side targets, encoder counts per 50 ms, + = forward
 *   M <a> <b> <c> <d>      per-wheel targets (A right rear, B left rear,
 *                          C right front, D left front; rewired 2026-12-19), + = forward
 *   S                      stop (brake) now
 *   P                      ping, answers PONG (does not refresh motion timeout)
 *   Q                      print one telemetry line now
 * Targets are clamped to +/-MAX_TARGET. A motion command must be repeated at
 * least every CMD_TIMEOUT_MS, otherwise the car brakes ("TIMEOUT STOP").
 *
 * Telemetry every 200 ms while moving (and once per second when idle):
 *   T <ms> <state> tgt=a,b,c,d spd=a,b,c,d pwm=a,b,c,d enc=a,b,c,d
 * spd = normalized counts per 50 ms (+ = forward), enc = normalized totals.
 */
#include <stdint.h>

#define REG32(address) (*(volatile uint32_t *)(address))
#define RCC_AHB1ENR REG32(0x40023830u)
#define RCC_APB1ENR REG32(0x40023840u)
#define RCC_APB2ENR REG32(0x40023844u)
#define RCC_CSR     REG32(0x40023874u)
#define IWDG_KR     REG32(0x40003000u)
#define IWDG_PR     REG32(0x40003004u)
#define IWDG_RLR    REG32(0x40003008u)
#define NVIC_ISER1  REG32(0xe000e104u)
#define GPIOA 0x40020000u
#define GPIOB 0x40020400u
#define GPIOE 0x40021000u
#define TIM1  0x40010000u
#define TIM2  0x40000000u
#define TIM3  0x40000400u
#define TIM4  0x40000800u
#define TIM5  0x40000C00u
#define TIM9  0x40014000u
#define TIM10 0x40014400u
#define TIM11 0x40014800u
#define USART1 0x40011000u
#define USART2 0x40004400u
#define GPIOD 0x40020C00u
#define USART_SR(u)  REG32((u) + 0x00u)
#define USART_DR(u)  REG32((u) + 0x04u)

#define TIMER_PERIOD 1599u
#define PWM_FULL (TIMER_PERIOD + 1u)
#define START_PWM 110
#define TURN_START_PWM 300     /* skid-steer spin needs ~25 % to break tyre scrub */
#define MAX_STEP 48
#define MAX_PWM 800            /* 50 % of 11.7 V ~ 5.9 V average; motors are 7.4 V */
#define TURN_MAX_PWM 1040      /* 65 % ~ 7.6 V average, only while spinning in place */
#define MAX_TARGET 120         /* counts / 50 ms */
#define RAMP_PER_TICK 8        /* target slew, counts / 50 ms per 50 ms */
#define CMD_TIMEOUT_MS 300u
#define CONTROL_MS 50u

#define TIM_REG(timer, offset) REG32((timer) + (offset))
#define CCR(timer, channel) TIM_REG((timer), 0x34u + 4u * ((channel) - 1u))

extern uint32_t __bss_start__, __bss_end__;

static volatile uint32_t milliseconds;
/* Two command inputs: [0] USART1 = USB (CH9102), [1] USART2 = ESP32 on the
 * Bluetooth socket H3 (PD5 = TX to ESP32, PD6 = RX from ESP32). */
typedef struct {
    volatile uint8_t buf[128];
    volatile uint8_t head;                /* written by ISR */
    uint8_t tail;                         /* read by main loop */
    volatile uint32_t overruns;
    char line[48];
    uint8_t length;
    uint8_t overflow;
} rx_port;
static rx_port ports[2];

void reset_handler(void);
void fault_handler(void);
void systick_handler(void) { ++milliseconds; }

static void uart_rx(uint32_t usart, rx_port *p)
{
    uint32_t sr = USART_SR(usart);
    uint8_t byte = (uint8_t)USART_DR(usart);  /* SR then DR read also clears ORE */
    if (sr & (1u << 3)) ++p->overruns;
    if (sr & (1u << 5)) {
        uint8_t next = (uint8_t)((p->head + 1u) % sizeof(p->buf));
        if (next != p->tail) { p->buf[p->head] = byte; p->head = next; }
        else ++p->overruns;
    }
}
void usart1_handler(void) { uart_rx(USART1, &ports[0]); }
void usart2_handler(void) { uart_rx(USART2, &ports[1]); }

/* 16 core vectors + 39 external interrupts (USART1 IRQ 37, USART2 IRQ 38). */
#define VECTORS (16 + 39)
__attribute__((section(".vectors"), used))
const uintptr_t vector_table[VECTORS] = {
    [0] = 0x20020000u,
    [1] = (uintptr_t)reset_handler,
    [2] = (uintptr_t)fault_handler, [3] = (uintptr_t)fault_handler,
    [4] = (uintptr_t)fault_handler, [5] = (uintptr_t)fault_handler,
    [6] = (uintptr_t)fault_handler,
    [11] = (uintptr_t)fault_handler, [12] = (uintptr_t)fault_handler,
    [14] = (uintptr_t)fault_handler,
    [15] = (uintptr_t)systick_handler,
    [16 + 37] = (uintptr_t)usart1_handler,
    [16 + 38] = (uintptr_t)usart2_handler,
};

static void gpio_af(uint32_t port, unsigned pin, unsigned af)
{
    unsigned shift = pin * 2u;
    unsigned af_shift = (pin % 8u) * 4u;
    uint32_t af_reg = port + 0x20u + (pin / 8u) * 4u;
    REG32(af_reg) = (REG32(af_reg) & ~(15u << af_shift)) | (af << af_shift);
    REG32(port + 0x04u) &= ~(1u << pin);
    REG32(port + 0x08u) |= 3u << shift;
    REG32(port + 0x0cu) = (REG32(port + 0x0cu) & ~(3u << shift)) | (2u << shift);
    REG32(port) = (REG32(port) & ~(3u << shift)) | (2u << shift);
}

static void pwm_timer(uint32_t timer, unsigned channels)
{
    TIM_REG(timer, 0x28) = 0;
    TIM_REG(timer, 0x2c) = TIMER_PERIOD;
    TIM_REG(timer, 0x18) = channels > 1 ? 0x6868u : 0x68u;
    if (channels == 4) TIM_REG(timer, 0x1c) = 0x6868u;
    for (unsigned channel = 1; channel <= channels; ++channel) CCR(timer, channel) = PWM_FULL;
    TIM_REG(timer, 0x20) = channels == 4 ? 0x1111u : channels == 2 ? 0x11u : 1u;
    TIM_REG(timer, 0x14) = 1;
    if (timer == TIM1) TIM_REG(timer, 0x44) = 1u << 15;
    TIM_REG(timer, 0x00) = 0x81;
}

static void encoder_timer(uint32_t timer)
{
    TIM_REG(timer, 0x2c) = 0xffffu;
    TIM_REG(timer, 0x18) = 0xa1a1u;
    TIM_REG(timer, 0x20) = 0x11;
    TIM_REG(timer, 0x08) = 3;
    TIM_REG(timer, 0x14) = 1;
    TIM_REG(timer, 0x24) = 0;
    TIM_REG(timer, 0x00) = 1;
}

/* Signed duty per wheel, + = physical forward. 0 = brake (both inputs high).
 * Calibrated in the self-test firmware: forward pulses PB9 (A), PE6 (B),
 * PE9 (C), PE13 (D); reverse pulses the paired pin. */
static void drive_wheel(volatile uint32_t *fwd, volatile uint32_t *rev, int32_t duty)
{
    if (duty > 0)      { *rev = PWM_FULL; *fwd = PWM_FULL - (uint32_t)duty; }
    else if (duty < 0) { *fwd = PWM_FULL; *rev = PWM_FULL - (uint32_t)(-duty); }
    else               { *fwd = PWM_FULL; *rev = PWM_FULL; }
}

static void set_duty(const int32_t duty[4])
{
    drive_wheel(&CCR(TIM11, 1), &CCR(TIM10, 1), duty[0]); /* A right rear */
    drive_wheel(&CCR(TIM9, 2),  &CCR(TIM9, 1),  duty[1]); /* B left rear  */
    drive_wheel(&CCR(TIM1, 1),  &CCR(TIM1, 2),  duty[2]); /* C right front */
    drive_wheel(&CCR(TIM1, 3),  &CCR(TIM1, 4),  duty[3]); /* D left front */
}

static void brake_all(void)
{
    CCR(TIM10, 1) = PWM_FULL; CCR(TIM11, 1) = PWM_FULL;
    CCR(TIM9, 1) = PWM_FULL;  CCR(TIM9, 2) = PWM_FULL;
    CCR(TIM1, 1) = PWM_FULL;  CCR(TIM1, 2) = PWM_FULL;
    CCR(TIM1, 3) = PWM_FULL;  CCR(TIM1, 4) = PWM_FULL;
}

void fault_handler(void)
{
    if (RCC_APB2ENR & 1u) brake_all();
    for (;;) __asm volatile("wfi");       /* IWDG resets us into a stopped boot */
}

static void init_hardware(void)
{
    for (uint32_t *p = &__bss_start__; p < &__bss_end__; ++p) *p = 0;

    RCC_AHB1ENR |= (1u << 0) | (1u << 1) | (1u << 3) | (1u << 4);
    RCC_APB1ENR |= 0x0fu | (1u << 17);
    RCC_APB2ENR |= (1u << 0) | (1u << 4) | (7u << 16);
    (void)RCC_APB2ENR;

    pwm_timer(TIM1, 4);
    pwm_timer(TIM9, 2);
    pwm_timer(TIM10, 1);
    pwm_timer(TIM11, 1);
    gpio_af(GPIOB, 8, 3); gpio_af(GPIOB, 9, 3);
    gpio_af(GPIOE, 5, 3); gpio_af(GPIOE, 6, 3);
    gpio_af(GPIOE, 9, 1); gpio_af(GPIOE, 11, 1);
    gpio_af(GPIOE, 13, 1); gpio_af(GPIOE, 14, 1);

    gpio_af(GPIOA, 15, 1); gpio_af(GPIOB, 3, 1);
    gpio_af(GPIOB, 4, 2); gpio_af(GPIOB, 5, 2);
    gpio_af(GPIOB, 6, 2); gpio_af(GPIOB, 7, 2);
    gpio_af(GPIOA, 0, 2); gpio_af(GPIOA, 1, 2);
    encoder_timer(TIM2); encoder_timer(TIM3);
    encoder_timer(TIM4); encoder_timer(TIM5);

    gpio_af(GPIOA, 9, 7); gpio_af(GPIOA, 10, 7);
    REG32(USART1 + 0x0c) = 0;             /* drop bootloader's 8E1 setup */
    REG32(USART1 + 0x10) = 0;
    REG32(USART1 + 0x14) = 0;
    REG32(USART1 + 0x08) = 139;           /* 16 MHz / 115200 */
    (void)USART_SR(USART1); (void)USART_DR(USART1);
    REG32(USART1 + 0x0c) = 0x202cu;       /* UE, RXNEIE, TE, RE; 8N1 */

    gpio_af(GPIOD, 5, 7); gpio_af(GPIOD, 6, 7);
    REG32(GPIOD + 0x0cu) = (REG32(GPIOD + 0x0cu) & ~(3u << 12)) | (1u << 12); /* PD6 pull-up */
    REG32(USART2 + 0x08) = 139;           /* APB1 16 MHz / 115200 */
    (void)USART_SR(USART2); (void)USART_DR(USART2);
    REG32(USART2 + 0x0c) = 0x202cu;
    NVIC_ISER1 = (1u << (37 - 32)) | (1u << (38 - 32));

    /* IWDG: LSI ~32 kHz / 32 = ~1 kHz, reload 500 -> ~0.5 s. */
    IWDG_KR = 0xcccc;
    IWDG_KR = 0x5555;
    IWDG_PR = 3;
    IWDG_RLR = 500;
    IWDG_KR = 0xaaaa;

    REG32(0xe000ed08u) = 0x08000000u;
    REG32(0xe000e014u) = 15999;
    REG32(0xe000e018u) = 0;
    REG32(0xe000e010u) = 7;
    __asm volatile("cpsie i");
}

static void putc_uart(char c)
{
    while (!(USART_SR(USART1) & (1u << 7))) { }
    USART_DR(USART1) = (uint8_t)c;
    while (!(USART_SR(USART2) & (1u << 7))) { }
    USART_DR(USART2) = (uint8_t)c;
}

static void say(const char *text) { while (*text) putc_uart(*text++); }

static void number(int32_t value)
{
    char buffer[12];
    unsigned i = sizeof(buffer) - 1;
    buffer[i] = 0;
    uint32_t magnitude = value < 0 ? (uint32_t)(-value) : (uint32_t)value;
    if (value < 0) putc_uart('-');
    do { buffer[--i] = (char)('0' + magnitude % 10u); magnitude /= 10u; } while (magnitude);
    say(buffer + i);
}

static void list4(const char *label, const int32_t v[4])
{
    say(label);
    for (unsigned i = 0; i < 4; ++i) { if (i) putc_uart(','); number(v[i]); }
}

/* ---- state ---- */
static const int8_t polarity[4] = {-1, +1, -1, +1};   /* raw count sign when moving forward */
static const uint32_t encoders[4] = {TIM2, TIM3, TIM4, TIM5};
static int32_t command[4];     /* requested targets */
static int32_t target[4];      /* ramped targets actually controlled */
static int32_t speed[4];       /* normalized counts in last 50 ms */
static int32_t total[4];       /* normalized cumulative counts */
static int32_t duty[4];
static uint16_t previous[4];
static uint32_t command_deadline;
static uint8_t active;         /* motion command currently valid */

static void stop_now(const char *reason)
{
    for (unsigned i = 0; i < 4; ++i) { command[i] = target[i] = duty[i] = 0; }
    brake_all();
    if (active && reason) { say(reason); say("\r\n"); }
    active = 0;
}

static void telemetry(void)
{
    say("T "); number((int32_t)milliseconds);
    say(active ? " RUN" : " STOP");
    list4(" tgt=", target);
    list4(" spd=", speed);
    list4(" pwm=", duty);
    list4(" enc=", total);
    say("\r\n");
}

static int32_t clamp(int32_t v, int32_t lo, int32_t hi) { return v < lo ? lo : v > hi ? hi : v; }

/* Parse up to n signed integers after the command letter. Returns count. */
static unsigned parse_ints(const char *s, int32_t *out, unsigned n)
{
    unsigned count = 0;
    while (*s && count < n) {
        while (*s == ' ' || *s == ',' || *s == '\t') ++s;
        if (!*s) break;
        int sign = 1;
        if (*s == '-') { sign = -1; ++s; } else if (*s == '+') ++s;
        if (*s < '0' || *s > '9') return 0xffu;
        int32_t v = 0;
        while (*s >= '0' && *s <= '9') { if (v < 100000) v = v * 10 + (*s - '0'); ++s; }
        out[count++] = sign * v;
    }
    while (*s == ' ' || *s == '\t') ++s;
    return *s ? 0xffu : count;
}

static void handle_line(const char *line)
{
    int32_t v[4];
    char op = line[0];
    if (op >= 'a' && op <= 'z') op = (char)(op - 32);
    if (op == 'S' && !line[1]) { stop_now(0); say("OK STOP\r\n"); return; }
    if (op == 'P' && !line[1]) { say("PONG\r\n"); return; }
    if (op == 'Q' && !line[1]) { telemetry(); return; }
    if (op == 'V' && parse_ints(line + 1, v, 2) == 2) {
        int32_t l = clamp(v[0], -MAX_TARGET, MAX_TARGET);
        int32_t r = clamp(v[1], -MAX_TARGET, MAX_TARGET);
        command[0] = r; command[1] = l; command[2] = r; command[3] = l;
    } else if (op == 'M' && parse_ints(line + 1, v, 4) == 4) {
        for (unsigned i = 0; i < 4; ++i) command[i] = clamp(v[i], -MAX_TARGET, MAX_TARGET);
    } else {
        say("ERR "); say(line); say("\r\n");
        return;
    }
    if (!active) {
        for (unsigned i = 0; i < 4; ++i) previous[i] = (uint16_t)TIM_REG(encoders[i], 0x24);
    }
    active = 1;
    command_deadline = milliseconds + CMD_TIMEOUT_MS;
}

static void control_step(void)
{
    int spinning = 0, pos = 0, neg = 0;
    for (unsigned i = 0; i < 4; ++i) { pos |= command[i] > 0; neg |= command[i] < 0; }
    spinning = pos && neg;
    for (unsigned i = 0; i < 4; ++i) {
        uint16_t current = (uint16_t)TIM_REG(encoders[i], 0x24);
        int32_t delta = (int16_t)(current - previous[i]) * polarity[i];
        previous[i] = current;
        speed[i] = delta;
        total[i] += delta;
        if (!active) continue;

        int32_t step = command[i] - target[i];
        target[i] += clamp(step, -RAMP_PER_TICK, RAMP_PER_TICK);

        if (target[i] == 0) { duty[i] = 0; continue; }
        int32_t sign = target[i] > 0 ? 1 : -1;
        if (duty[i] == 0 || (duty[i] > 0) != (sign > 0)) duty[i] = sign * (spinning ? TURN_START_PWM : START_PWM);
        int32_t adjustment = clamp((target[i] - delta) / 2, -MAX_STEP, MAX_STEP);
        int32_t next = duty[i] + adjustment;
        /* never let the controller push the wheel against the requested direction */
        int32_t limit = spinning ? TURN_MAX_PWM : MAX_PWM;
        next = sign > 0 ? clamp(next, 0, limit) : clamp(next, -limit, 0);
        duty[i] = next;
    }
    if (active) set_duty(duty);
}

void reset_handler(void)
{
    uint32_t csr = RCC_CSR;
    init_hardware();
    RCC_CSR |= 1u << 24;                  /* clear reset flags */
    brake_all();
    say("\r\nC30D DRIVE READY v1.4 reset=");
    say(csr & (1u << 29) ? "IWDG" : csr & (1u << 28) ? "SOFT" : csr & (1u << 27) ? "POR"
        : csr & (1u << 26) ? "PIN" : "OTHER");
    say(" timeout_ms="); number(CMD_TIMEOUT_MS);
    say(" max_target="); number(MAX_TARGET);
    say("\r\n");

    for (unsigned i = 0; i < 4; ++i) previous[i] = (uint16_t)TIM_REG(encoders[i], 0x24);

    uint32_t next_tick = milliseconds + CONTROL_MS;
    uint32_t tick_count = 0;

    for (;;) {
        IWDG_KR = 0xaaaa;

        for (unsigned k = 0; k < 2; ++k) {
            rx_port *p = &ports[k];
            while (p->tail != p->head) {
                char c = (char)p->buf[p->tail];
                p->tail = (uint8_t)((p->tail + 1u) % sizeof(p->buf));
                if (c == '\n' || c == '\r') {
                    if (p->length && !p->overflow) { p->line[p->length] = 0; handle_line(p->line); }
                    p->length = 0; p->overflow = 0;
                } else if (p->length < sizeof(p->line) - 1) {
                    p->line[p->length++] = c;
                } else {
                    p->overflow = 1;
                }
            }
        }

        if (active && (int32_t)(milliseconds - command_deadline) >= 0) stop_now("TIMEOUT STOP");

        if ((int32_t)(milliseconds - next_tick) >= 0) {
            next_tick += CONTROL_MS;
            ++tick_count;
            control_step();
            if (active ? (tick_count % 4u == 0) : (tick_count % 20u == 0)) telemetry();
        }
        __asm volatile("wfi");
    }
}
