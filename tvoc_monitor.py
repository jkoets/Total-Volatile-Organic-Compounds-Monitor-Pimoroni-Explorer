"""
TVOC Monitor  -  Pimoroni Explorer (RP2350) + Waveshare TVOC Sensor
-------------------------------------------------------------------

Displays live TVOC / CO2 / CH2O readings on the Explorer's 320x240 LCD,
with a 60-second sparkline and peak tracker so you can walk around and
see spikes happen in different rooms.

Wiring (6-pin Waveshare cable -> Explorer):
    Sensor VCC   (pin 1) -> Explorer 5V
    Sensor GND   (pin 2) -> Explorer GND
    Sensor TXD   (pin 3) -> Explorer GP1   (UART0 RX)
    Sensor RXD   (pin 4) -> Explorer GP0   (UART0 TX)
    Sensor RST   (pin 5) -> leave unconnected
    Sensor ALM   (pin 6) -> leave unconnected (optional TVOC>2ppm alarm)

Note: the sensor's logic level is 3.3V, but VCC MUST be 5V (drives the
heater). The TX/RX lines are safe for the RP2350 at 3.3V.

Sensor defaults: 115200 8N1, active upload mode at 1 Hz. No commands
required to get data - the sensor streams 11-byte frames on its own.

Frame layout (active mode, 11 bytes):
    [0]  0xFE         frame header
    [1]  air level    1=excellent 2=good 3=medium 4=poor
    [2]  reserved
    [3..4]  CO2 high/low byte    -> ppm  = (H*256 + L)
    [5..6]  CH2O high/low byte   -> ppb  = (H*256 + L)
    [7..8]  TVOC high/low byte   -> ppm  = (H*256 + L) / 1000
    [9]  checksum     = sum(bytes[3:9]) & 0xFF    (per Waveshare API)
    [10] 0x16         frame footer

Startup time is ~120s per the datasheet - the sensor is already
streaming frames during this window, but readings aren't reliable yet.
The display shows a warmup countdown and dims the TVOC number until
it's done.

Controls:
    Button A (top left)  - reset peak TVOC + sparkline history
"""

import time
import explorer
from machine import UART, Pin


# --- UART config -----------------------------------------------------
UART_ID = 0
TX_PIN  = 0     # Explorer GP0  -> sensor RXD
RX_PIN  = 1     # Explorer GP1  <- sensor TXD
BAUD    = 115200

FRAME_LEN = 11
HEADER    = 0xFE
FOOTER    = 0x16

WARMUP_S  = 120   # sensor datasheet says <120 s startup time


# --- Display setup ---------------------------------------------------
display  = explorer.display
W, H     = display.get_bounds()
display.set_font("bitmap8")

# RGB565 pens
BG      = display.create_pen(12, 12, 20)
DIM     = display.create_pen(70, 70, 85)
GREY    = display.create_pen(140, 140, 150)
WHITE   = display.create_pen(255, 255, 255)
CYAN    = display.create_pen(80, 200, 230)
CYAN_D  = display.create_pen(30, 80, 100)   # dim cyan during warmup

GREEN   = display.create_pen(50, 200, 70)     # level 1: Excellent
LIME    = display.create_pen(180, 210, 50)    # level 2: Good
ORANGE  = display.create_pen(240, 160, 40)    # level 3: Medium
RED     = display.create_pen(230, 60, 60)     # level 4: Poor

LEVEL_PENS   = {1: GREEN,  2: LIME, 3: ORANGE, 4: RED}
LEVEL_LABELS = {1: "Excellent", 2: "Good", 3: "Medium", 4: "Poor"}


# --- Rolling history for the sparkline -------------------------------
HISTORY_SIZE = 60   # samples (~60 s at 1 Hz)
history = []        # list of TVOC ppm floats; oldest first


def setup_uart():
    """Configure UART0 for the sensor's default 115200 8N1."""
    return UART(
        UART_ID,
        baudrate=BAUD,
        tx=Pin(TX_PIN),
        rx=Pin(RX_PIN),
        bits=8, parity=None, stop=1,
        timeout=200,   # ms - keep read() from blocking the UI thread
        rxbuf=64,      # plenty of room for a few queued frames
    )


def read_frame(uart):
    """
    Return one validated frame, or None if nothing valid is ready.

    We hunt for the HEADER byte first because we usually join the
    stream mid-frame. Then we read the rest, confirm the footer, and
    verify the checksum to reject garbled frames.
    """
    b = uart.read(1)
    while b and b[0] != HEADER:
        b = uart.read(1)
    if not b:
        return None

    rest = uart.read(FRAME_LEN - 1)
    if rest is None or len(rest) != FRAME_LEN - 1:
        return None

    frame = bytes([HEADER]) + rest
    if frame[-1] != FOOTER:
        return None

    # Checksum over the data payload bytes only (indices 3..8).
    if (sum(frame[3:9]) & 0xFF) != frame[9]:
        return None

    return frame


def parse_frame(frame):
    return {
        "level": frame[1],
        "co2":   (frame[3] << 8) | frame[4],   # ppm
        "ch2o":  (frame[5] << 8) | frame[6],   # ppb
        "tvoc":  ((frame[7] << 8) | frame[8]) / 1000.0,  # ppm
    }


def draw_sparkline(x, y, w, h, samples, peak):
    """Draw a mini bar chart of recent TVOC history into (x,y,w,h)."""
    # Frame
    display.set_pen(DIM)
    display.rectangle(x, y, w, h)
    display.set_pen(BG)
    display.rectangle(x + 1, y + 1, w - 2, h - 2)

    if not samples:
        return

    # Scale to the larger of peak or current max so shape is meaningful.
    y_max = max(peak, max(samples), 0.05)   # floor so tiny values still render
    n = len(samples)
    col_w = max(1, (w - 2) // HISTORY_SIZE)

    display.set_pen(CYAN)
    for i, v in enumerate(samples):
        # Map samples[0] to left, samples[-1] to right
        bar_h = int((h - 2) * min(v / y_max, 1.0))
        bx = x + 1 + i * col_w
        by = y + h - 1 - bar_h
        display.rectangle(bx, by, col_w, bar_h)


def draw_splash():
    display.set_pen(BG)
    display.clear()
    display.set_pen(WHITE)
    display.text("TVOC Monitor", 10, 10, scale=3)
    display.set_pen(GREY)
    display.text("waiting for sensor stream...", 10, 50, scale=2)
    display.text("(about 2 min to full warmup)", 10, 75, scale=2)
    display.update()


def draw_main(data, peak_tvoc, warmup_remaining, frame_count):
    display.set_pen(BG)
    display.clear()

    # --- Header bar -------------------------------------------------
    display.set_pen(DIM)
    display.rectangle(0, 0, W, 22)
    display.set_pen(WHITE)
    display.text("TVOC Monitor", 6, 5, scale=2)
    if warmup_remaining > 0:
        display.set_pen(ORANGE)
        display.text("WARMUP %ds" % warmup_remaining, 180, 5, scale=2)
    else:
        display.set_pen(GREEN)
        display.text("READY", 260, 5, scale=2)

    if data is None:
        display.set_pen(GREY)
        display.text("waiting for sensor...", 10, 100, scale=2)
        display.update()
        return

    # --- TVOC big number -------------------------------------------
    display.set_pen(WHITE)
    display.text("TVOC", 10, 28, scale=2)
    display.set_pen(CYAN if warmup_remaining == 0 else CYAN_D)
    display.text("%.3f" % data["tvoc"], 10, 46, scale=5)
    display.set_pen(WHITE)
    display.text("ppm", 245, 70, scale=2)

    # --- CO2 and CH2O row ------------------------------------------
    y = 108
    display.set_pen(GREY)
    display.text("CO2", 10, y, scale=2)
    display.text("CH2O", 170, y, scale=2)
    display.set_pen(WHITE)
    display.text("%d ppm" % data["co2"],  10, y + 18, scale=2)
    display.text("%d ppb" % data["ch2o"], 170, y + 18, scale=2)

    # --- Air quality bar -------------------------------------------
    y = 150
    lvl = max(1, min(4, data["level"]))
    bar_w = 180
    bar_h = 14
    display.set_pen(DIM)
    display.rectangle(10, y, bar_w, bar_h)
    display.set_pen(LEVEL_PENS[lvl])
    display.rectangle(10, y, int(bar_w * lvl / 4), bar_h)
    display.set_pen(WHITE)
    display.text(LEVEL_LABELS[lvl], 200, y - 1, scale=2)

    # --- Sparkline + peak + counter --------------------------------
    y = 175
    draw_sparkline(10, y, 220, 55, history, peak_tvoc)
    display.set_pen(GREY)
    display.text("peak", 240, y + 6, scale=2)
    display.set_pen(WHITE)
    display.text("%.3f" % peak_tvoc, 240, y + 24, scale=2)
    display.set_pen(DIM)
    display.text("#%d" % frame_count, 240, y + 42, scale=2)

    display.update()


def main():
    uart = setup_uart()
    draw_splash()

    start_ms      = time.ticks_ms()
    peak_tvoc     = 0.0
    frame_count   = 0
    last_data     = None
    last_draw_ms  = 0
    a_was_down    = False    # for simple rising-edge button detection

    while True:
        # --- Button A: reset peak + sparkline (rising-edge) --------
        a_down = (explorer.button_a.value() == 0)
        if a_down and not a_was_down:
            peak_tvoc = 0.0
            history.clear()
        a_was_down = a_down

        # --- Read UART ---------------------------------------------
        frame = read_frame(uart)
        if frame:
            data = parse_frame(frame)
            last_data = data
            frame_count += 1

            # Track peak and append to rolling history
            if data["tvoc"] > peak_tvoc:
                peak_tvoc = data["tvoc"]
            history.append(data["tvoc"])
            if len(history) > HISTORY_SIZE:
                history.pop(0)

        # --- Redraw at ~2 Hz (sensor only updates at 1 Hz anyway) --
        now = time.ticks_ms()
        if time.ticks_diff(now, last_draw_ms) > 500:
            elapsed = time.ticks_diff(now, start_ms) // 1000
            warmup_remaining = max(0, WARMUP_S - elapsed)
            draw_main(last_data, peak_tvoc, warmup_remaining, frame_count)
            last_draw_ms = now

        time.sleep_ms(10)


if __name__ == "__main__":
    main()
