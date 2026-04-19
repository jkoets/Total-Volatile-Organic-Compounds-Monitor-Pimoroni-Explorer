"""
Air Quality Monitor  -  Pimoroni Explorer (RP2350)
---------------------------------------------------
Portable multi-sensor station with a 3-page cycling display:

  Page 1: TVOC        - Waveshare sensor (UART)
  Page 2: Environment - BME280 on Multi-Sensor Stick (I2C)
  Page 3: Light       - LTR559 on Multi-Sensor Stick (I2C)

Wiring (TVOC sensor):
    Sensor VCC -> Explorer Servo V+ (5V)
    Sensor GND -> Explorer Servo GND
    Sensor TXD -> Explorer GP1   (UART0 RX)
    Sensor RXD -> Explorer GP0   (UART0 TX)   (unused, but harmless)

Multi-sensor stick plugs into either Qw/ST connector via JST-SH cable.
No wiring required.

Controls:
    X - Previous page
    Y - Next page
    A - Reset peak + sparkline on the current page
    B - Toggle CSV logging on/off

Logging:
    When logging is ON, writes one CSV row every LOG_INTERVAL_S seconds
    to /aq_log.csv (append mode across sessions). Includes a warmup
    flag so the first ~2 min per session can be filtered out later.

    Columns:
        elapsed_s, warmup, tvoc_ppm, co2_ppm, ch2o_ppb, level,
        temp_c, humidity_pct, pressure_hpa, lux, proximity
"""

import os
import time
from machine import UART, Pin

import explorer
from explorer import (
    display, i2c,
    button_a, button_b, button_x, button_y,
)

# Pre-bundled Pimoroni sensor libraries. Each is wrapped in try/except
# so if one sensor is missing or mis-detected, the other pages still
# work instead of crashing the whole program.
try:
    from breakout_bme280 import BreakoutBME280
    _BME_LIB_OK = True
except ImportError:
    _BME_LIB_OK = False

try:
    from breakout_ltr559 import BreakoutLTR559
    _LTR_LIB_OK = True
except ImportError:
    _LTR_LIB_OK = False


# =====================================================================
# Configuration
# =====================================================================

USE_FAHRENHEIT = True
LOG_PATH       = "/aq_log.csv"
LOG_INTERVAL_S = 5
WARMUP_S       = 120

HISTORY_SIZE   = 60


# =====================================================================
# Hardware constants
# =====================================================================

UART_ID    = 0
TX_PIN     = 0
RX_PIN     = 1
BAUD       = 115200
FRAME_LEN  = 11
FRAME_HEAD = 0xFE
FRAME_FOOT = 0x16

BME_ADDR = 0x76

PAGE_TVOC  = 0
PAGE_ENV   = 1
PAGE_LIGHT = 2
NUM_PAGES  = 3
PAGE_TITLES = {
    PAGE_TVOC:  "TVOC Monitor",
    PAGE_ENV:   "Environment",
    PAGE_LIGHT: "Light",
}


# =====================================================================
# Display setup
# =====================================================================
W, H = display.get_bounds()
display.set_font("bitmap8")

BG      = display.create_pen(12, 12, 20)
DIM     = display.create_pen(70, 70, 85)
GREY    = display.create_pen(140, 140, 150)
WHITE   = display.create_pen(255, 255, 255)
CYAN    = display.create_pen(80, 200, 230)
CYAN_D  = display.create_pen(30, 80, 100)
BLUE    = display.create_pen(80, 130, 230)
GREEN   = display.create_pen(50, 200, 70)
LIME    = display.create_pen(180, 210, 50)
YELLOW  = display.create_pen(230, 210, 60)
ORANGE  = display.create_pen(240, 160, 40)
RED     = display.create_pen(230, 60, 60)
PURPLE  = display.create_pen(180, 100, 200)

AQ_PENS   = {1: GREEN, 2: LIME, 3: ORANGE, 4: RED}
AQ_LABELS = {1: "Excellent", 2: "Good", 3: "Medium", 4: "Poor"}


# =====================================================================
# Sensor setup
# =====================================================================

uart = UART(
    UART_ID, baudrate=BAUD,
    tx=Pin(TX_PIN), rx=Pin(RX_PIN),
    bits=8, parity=None, stop=1,
    timeout=200, rxbuf=64,
)

bme = None
bme_status = "library missing"
if _BME_LIB_OK:
    try:
        bme = BreakoutBME280(i2c, address=BME_ADDR)
        bme_status = "ok"
    except Exception as e:
        bme_status = "init error: %s" % str(e)

ltr = None
ltr_status = "library missing"
if _LTR_LIB_OK:
    try:
        ltr = BreakoutLTR559(i2c)
        ltr_status = "ok"
    except Exception as e:
        ltr_status = "init error: %s" % str(e)


# =====================================================================
# Rolling histories (always grow, regardless of which page is visible)
# =====================================================================

tvoc_history = []   # ppm
temp_history = []   # degrees C
lux_history  = []   # lux


# =====================================================================
# TVOC frame reader + parser
# =====================================================================

def read_tvoc_frame():
    b = uart.read(1)
    while b and b[0] != FRAME_HEAD:
        b = uart.read(1)
    if not b:
        return None
    rest = uart.read(FRAME_LEN - 1)
    if rest is None or len(rest) != FRAME_LEN - 1:
        return None
    frame = bytes([FRAME_HEAD]) + rest
    if frame[-1] != FRAME_FOOT:
        return None
    if (sum(frame[3:9]) & 0xFF) != frame[9]:
        return None
    return frame


def parse_tvoc_frame(frame):
    return {
        "level": frame[1],
        "co2":   (frame[3] << 8) | frame[4],
        "ch2o":  (frame[5] << 8) | frame[6],
        "tvoc":  ((frame[7] << 8) | frame[8]) / 1000.0,
    }


def read_bme():
    if bme is None:
        return None
    try:
        t, p_pa, h = bme.read()
        return (t, p_pa / 100.0, h)
    except Exception:
        return None


def read_ltr():
    """Return (lux, proximity) or None."""
    if ltr is None:
        return None
    try:
        # LTR559 returns a 7-tuple: prox, then ALS channels, then lux
        prox, _, _, _, _, _, lux = ltr.get_reading()
        # The driver can briefly return None during integration cycles
        if lux is None:
            return None
        return (lux, prox if prox is not None else 0)
    except Exception:
        return None


# =====================================================================
# Human-readable descriptions
# =====================================================================

def describe_temp(temp_c):
    if temp_c < 10:   return ("very cold",  CYAN)
    if temp_c < 20:   return ("cold",       BLUE)
    if temp_c < 25:   return ("temperate",  GREEN)
    if temp_c < 30:   return ("warm",       YELLOW)
    return              ("very warm",  RED)


def describe_pressure(p_hpa):
    if p_hpa < 970:   return ("storm",     RED)
    if p_hpa < 990:   return ("rain",      ORANGE)
    if p_hpa < 1010:  return ("changing",  YELLOW)
    if p_hpa < 1030:  return ("fair",      GREEN)
    return              ("dry",       CYAN)


def describe_humidity(h_pct):
    if h_pct < 30:    return ("dry",          ORANGE)
    if h_pct < 50:    return ("comfortable",  GREEN)
    if h_pct < 60:    return ("humid",        YELLOW)
    return              ("very humid",   RED)


def describe_lux(lux):
    # Rough ranges calibrated to common real-world environments.
    if lux < 1:     return ("dark",           PURPLE)
    if lux < 10:    return ("very dim",       BLUE)
    if lux < 50:    return ("dim",            CYAN)
    if lux < 200:   return ("low",            LIME)
    if lux < 500:   return ("indoor",         GREEN)
    if lux < 1000:  return ("bright indoor",  YELLOW)
    if lux < 5000:  return ("very bright",    ORANGE)
    if lux < 25000: return ("daylight",       RED)
    return            ("direct sun",     WHITE)


def c_to_f(c):
    return c * 9.0 / 5.0 + 32.0


# =====================================================================
# Drawing primitives
# =====================================================================

def draw_sparkline(x, y, w, h, samples, peak, pen=CYAN):
    display.set_pen(DIM)
    display.rectangle(x, y, w, h)
    display.set_pen(BG)
    display.rectangle(x + 1, y + 1, w - 2, h - 2)

    if not samples:
        return

    y_max = max(peak, max(samples), 0.05)
    col_w = max(1, (w - 2) // HISTORY_SIZE)

    display.set_pen(pen)
    for i, v in enumerate(samples):
        bar_h = int((h - 2) * min(v / y_max, 1.0))
        bx = x + 1 + i * col_w
        by = y + h - 1 - bar_h
        display.rectangle(bx, by, col_w, bar_h)


def draw_log_sparkline(x, y, w, h, samples, pen=YELLOW):
    """Log-scale sparkline for wide-ranging data like lux."""
    import math

    display.set_pen(DIM)
    display.rectangle(x, y, w, h)
    display.set_pen(BG)
    display.rectangle(x + 1, y + 1, w - 2, h - 2)

    if not samples:
        return

    # log10 with a floor so zero/tiny values don't blow up
    def lg(v):
        if v < 0.1:
            return -1.0
        return math.log(v) / math.log(10)

    vals = [lg(v) for v in samples]
    v_min = min(vals + [-1.0])
    v_max = max(vals + [v_min + 1.0])
    span = max(0.5, v_max - v_min)

    col_w = max(1, (w - 2) // HISTORY_SIZE)

    display.set_pen(pen)
    for i, lv in enumerate(vals):
        frac = (lv - v_min) / span
        bar_h = int((h - 2) * max(0.0, min(frac, 1.0)))
        bx = x + 1 + i * col_w
        by = y + h - 1 - bar_h
        display.rectangle(bx, by, col_w, bar_h)


def draw_header(title, page_idx, warmup_remaining, logging_on, log_rows):
    display.set_pen(DIM)
    display.rectangle(0, 0, W, 22)

    display.set_pen(WHITE)
    display.text(title, 6, 5, scale=2)

    display.set_pen(GREY)
    display.text("[%d/%d]" % (page_idx + 1, NUM_PAGES), 140, 5, scale=2)

    if warmup_remaining > 0:
        display.set_pen(ORANGE)
        display.text("WARMUP %ds" % warmup_remaining, 190, 5, scale=2)
    elif logging_on:
        display.set_pen(RED)
        display.text("REC %d" % log_rows, 220, 5, scale=2)


def draw_button_hints():
    y = H - 14
    display.set_pen(DIM)
    display.rectangle(0, y, W, 14)
    display.set_pen(GREY)
    display.text("X< Y>   A:reset   B:log", 6, y + 3, scale=1)


# =====================================================================
# Page drawers
# =====================================================================

def draw_page_tvoc(data, peak_tvoc, frame_count, warmup_remaining):
    display.set_pen(WHITE)
    display.text("TVOC", 10, 28, scale=2)

    if data is None:
        display.set_pen(GREY)
        display.text("waiting for sensor...", 10, 80, scale=2)
        return

    display.set_pen(CYAN if warmup_remaining == 0 else CYAN_D)
    display.text("%.3f" % data["tvoc"], 10, 46, scale=5)
    display.set_pen(WHITE)
    display.text("ppm", 245, 70, scale=2)

    y = 104
    display.set_pen(GREY)
    display.text("CO2", 10, y, scale=2)
    display.text("CH2O", 170, y, scale=2)
    display.set_pen(WHITE)
    display.text("%d ppm" % data["co2"],  10, y + 18, scale=2)
    display.text("%d ppb" % data["ch2o"], 170, y + 18, scale=2)

    y = 144
    lvl = max(1, min(4, data["level"]))
    bar_w = 180
    bar_h = 14
    display.set_pen(DIM)
    display.rectangle(10, y, bar_w, bar_h)
    display.set_pen(AQ_PENS[lvl])
    display.rectangle(10, y, int(bar_w * lvl / 4), bar_h)
    display.set_pen(WHITE)
    display.text(AQ_LABELS[lvl], 200, y - 1, scale=2)

    y = 170
    draw_sparkline(10, y, 220, 50, tvoc_history, peak_tvoc, pen=CYAN)
    display.set_pen(GREY)
    display.text("peak", 240, y + 4, scale=2)
    display.set_pen(WHITE)
    display.text("%.3f" % peak_tvoc, 240, y + 20, scale=2)
    display.set_pen(DIM)
    display.text("#%d" % frame_count, 240, y + 38, scale=2)


def draw_page_env(env, temp_peak):
    if bme is None:
        display.set_pen(RED)
        display.text("BME280 missing", 10, 90, scale=3)
        display.set_pen(WHITE)
        display.text(bme_status, 10, 120, scale=2)
        display.set_pen(GREY)
        display.text("check Qw/ST cable", 10, 145, scale=2)
        return

    if env is None:
        display.set_pen(GREY)
        display.text("reading sensor...", 10, 80, scale=2)
        return

    temp_c, pres_hpa, hum_pct = env

    y = 32
    display.set_pen(GREY)
    display.text("Temp", 10, y, scale=2)
    if USE_FAHRENHEIT:
        temp_str = "%.1f F" % c_to_f(temp_c)
    else:
        temp_str = "%.1f C" % temp_c
    desc, pen = describe_temp(temp_c)
    display.set_pen(pen)
    display.text(temp_str, 70, y, scale=3)
    display.set_pen(WHITE)
    display.text(desc, 70, y + 24, scale=2)

    y = 90
    display.set_pen(GREY)
    display.text("Humid", 10, y, scale=2)
    desc, pen = describe_humidity(hum_pct)
    display.set_pen(pen)
    display.text("%.0f %%" % hum_pct, 70, y, scale=3)
    display.set_pen(WHITE)
    display.text(desc, 70, y + 24, scale=2)

    y = 148
    display.set_pen(GREY)
    display.text("Press", 10, y, scale=2)
    desc, pen = describe_pressure(pres_hpa)
    display.set_pen(pen)
    display.text("%.0f hPa" % pres_hpa, 70, y, scale=3)
    display.set_pen(WHITE)
    display.text(desc, 70, y + 24, scale=2)

    draw_sparkline(190, 32, 100, 40, temp_history, temp_peak, pen=ORANGE)
    display.set_pen(GREY)
    display.text("temp 60s", 190, 74, scale=1)


def draw_page_light(ltr_data, lux_peak):
    if ltr is None:
        display.set_pen(RED)
        display.text("LTR559 missing", 10, 90, scale=3)
        display.set_pen(WHITE)
        display.text(ltr_status, 10, 120, scale=2)
        display.set_pen(GREY)
        display.text("check Qw/ST cable", 10, 145, scale=2)
        return

    if ltr_data is None:
        display.set_pen(GREY)
        display.text("reading sensor...", 10, 80, scale=2)
        return

    lux, prox = ltr_data

    # --- Big lux number ---
    display.set_pen(WHITE)
    display.text("Lux", 10, 30, scale=2)

    desc, pen = describe_lux(lux)
    display.set_pen(pen)
    if lux < 1:
        lux_str = "%.2f" % lux
    elif lux < 100:
        lux_str = "%.1f" % lux
    else:
        lux_str = "%.0f" % lux
    # Pick a size that fits - scale 5 digits are ~35px wide each
    scale = 5 if len(lux_str) <= 5 else 4
    display.text(lux_str, 10, 52, scale=scale)

    display.set_pen(WHITE)
    display.text(desc, 10, 105, scale=2)

    # --- Proximity ---
    y = 140
    display.set_pen(GREY)
    display.text("Proximity", 10, y, scale=2)
    display.set_pen(WHITE)
    # Unitless 0-2047-ish closeness. Higher = closer, 0 = nothing near.
    display.text("%d" % prox, 150, y, scale=3)

    bar_w = 180
    bar_h = 8
    by = y + 26
    display.set_pen(DIM)
    display.rectangle(10, by, bar_w, bar_h)
    display.set_pen(GREEN if prox < 100 else (YELLOW if prox < 500 else ORANGE))
    frac = min(1.0, prox / 2000.0)
    display.rectangle(10, by, int(bar_w * frac), bar_h)

    # --- Log-scale sparkline ---
    y = 185
    draw_log_sparkline(10, y, 220, 40, lux_history, pen=YELLOW)
    display.set_pen(GREY)
    display.text("lux 60s (log)", 10, y + 42, scale=1)

    display.set_pen(GREY)
    display.text("peak", 240, y + 2, scale=2)
    display.set_pen(WHITE)
    if lux_peak < 100:
        peak_str = "%.1f" % lux_peak
    else:
        peak_str = "%.0f" % lux_peak
    display.text(peak_str, 240, y + 20, scale=2)


# =====================================================================
# CSV logging
# =====================================================================

log_file = None
log_rows = 0


def logging_start():
    global log_file, log_rows
    needs_header = True
    try:
        os.stat(LOG_PATH)
        needs_header = False
    except OSError:
        pass
    try:
        log_file = open(LOG_PATH, "a")
    except OSError as e:
        print("Could not open log file:", e)
        log_file = None
        return
    if needs_header:
        log_file.write(
            "elapsed_s,warmup,tvoc_ppm,co2_ppm,ch2o_ppb,level,"
            "temp_c,humidity_pct,pressure_hpa,"
            "lux,proximity\n"
        )
        log_file.flush()
    log_rows = 0
    print("Logging started ->", LOG_PATH)


def logging_stop():
    global log_file
    if log_file is not None:
        try:
            log_file.flush()
            log_file.close()
        except Exception:
            pass
        log_file = None
        print("Logging stopped. Wrote", log_rows, "rows this session.")


def logging_write(elapsed_s, warmup, tvoc_data, env, ltr_data):
    global log_rows
    if log_file is None:
        return

    def fmt(v, spec=None):
        if v is None or v == "":
            return ""
        if spec is None:
            return str(v)
        return spec.format(v)

    t = tvoc_data or {}
    temp_c, pres_hpa, hum = env or (None, None, None)
    lux, prox = ltr_data if ltr_data else (None, None)

    row = "{},{},{},{},{},{},{},{},{},{},{}\n".format(
        elapsed_s,
        1 if warmup else 0,
        fmt(t.get("tvoc"), "{:.3f}"),
        fmt(t.get("co2")),
        fmt(t.get("ch2o")),
        fmt(t.get("level")),
        fmt(temp_c,   "{:.2f}"),
        fmt(hum,      "{:.1f}"),
        fmt(pres_hpa, "{:.2f}"),
        fmt(lux,      "{:.2f}"),
        fmt(prox),
    )
    try:
        log_file.write(row)
        log_rows += 1
        if log_rows % 3 == 0:
            log_file.flush()
    except Exception as e:
        print("Log write error:", e)


# =====================================================================
# Splash
# =====================================================================

def draw_splash():
    display.set_pen(BG)
    display.clear()
    display.set_pen(WHITE)
    display.text("Air Quality Monitor", 10, 10, scale=3)
    display.set_pen(GREY)
    display.text("starting up...", 10, 50, scale=2)
    display.text("BME280: %s" % bme_status, 10, 75, scale=2)
    display.text("LTR559: %s" % ltr_status, 10, 95, scale=2)
    display.text("waiting for TVOC stream", 10, 115, scale=2)
    display.text("(about 2 min to full warmup)", 10, 135, scale=2)
    display.update()


# =====================================================================
# Main
# =====================================================================

def main():
    draw_splash()

    page         = PAGE_TVOC
    peak_tvoc    = 0.0
    temp_peak_c  = 0.0
    lux_peak     = 0.0
    frame_count  = 0
    last_tvoc    = None
    last_env     = None
    last_ltr     = None
    last_env_read = 0
    last_ltr_read = 0
    last_draw_ms = 0
    last_log_s   = -LOG_INTERVAL_S
    logging_on   = False
    start_ms     = time.ticks_ms()

    prev = {
        "a": button_a.value() == 0,
        "b": button_b.value() == 0,
        "x": button_x.value() == 0,
        "y": button_y.value() == 0,
    }

    def pressed(btn, pin):
        is_down = (pin.value() == 0)
        hit = is_down and not prev[btn]
        prev[btn] = is_down
        return hit

    while True:
        now_ms = time.ticks_ms()
        elapsed_s = time.ticks_diff(now_ms, start_ms) // 1000
        warmup_remaining = max(0, WARMUP_S - elapsed_s)

        # --- Buttons ---
        if pressed("x", button_x):
            page = (page - 1) % NUM_PAGES
            last_draw_ms = 0
        if pressed("y", button_y):
            page = (page + 1) % NUM_PAGES
            last_draw_ms = 0
        if pressed("a", button_a):
            if page == PAGE_TVOC:
                peak_tvoc = 0.0
                tvoc_history.clear()
            elif page == PAGE_ENV:
                temp_peak_c = 0.0
                temp_history.clear()
            else:
                lux_peak = 0.0
                lux_history.clear()
            last_draw_ms = 0
        if pressed("b", button_b):
            if logging_on:
                logging_stop()
                logging_on = False
            else:
                logging_start()
                logging_on = (log_file is not None)
            last_draw_ms = 0

        # --- TVOC read ---
        frame = read_tvoc_frame()
        if frame:
            last_tvoc = parse_tvoc_frame(frame)
            frame_count += 1
            if last_tvoc["tvoc"] > peak_tvoc:
                peak_tvoc = last_tvoc["tvoc"]
            tvoc_history.append(last_tvoc["tvoc"])
            if len(tvoc_history) > HISTORY_SIZE:
                tvoc_history.pop(0)

        # --- BME read (1 Hz) ---
        if time.ticks_diff(now_ms, last_env_read) > 1000:
            last_env = read_bme()
            last_env_read = now_ms
            if last_env is not None:
                temp_c = last_env[0]
                if temp_c > temp_peak_c:
                    temp_peak_c = temp_c
                temp_history.append(temp_c)
                if len(temp_history) > HISTORY_SIZE:
                    temp_history.pop(0)

        # --- LTR read (1 Hz) ---
        if time.ticks_diff(now_ms, last_ltr_read) > 1000:
            last_ltr = read_ltr()
            last_ltr_read = now_ms
            if last_ltr is not None:
                lux = last_ltr[0]
                if lux > lux_peak:
                    lux_peak = lux
                lux_history.append(lux)
                if len(lux_history) > HISTORY_SIZE:
                    lux_history.pop(0)

        # --- Logging ---
        if logging_on and (elapsed_s - last_log_s) >= LOG_INTERVAL_S:
            logging_write(elapsed_s, warmup_remaining > 0,
                          last_tvoc, last_env, last_ltr)
            last_log_s = elapsed_s

        # --- Display (~2 Hz) ---
        if time.ticks_diff(now_ms, last_draw_ms) > 500:
            display.set_pen(BG)
            display.clear()

            draw_header(PAGE_TITLES[page], page,
                        warmup_remaining, logging_on, log_rows)

            if page == PAGE_TVOC:
                draw_page_tvoc(last_tvoc, peak_tvoc, frame_count,
                               warmup_remaining)
            elif page == PAGE_ENV:
                draw_page_env(last_env, temp_peak_c)
            else:
                draw_page_light(last_ltr, lux_peak)

            draw_button_hints()
            display.update()
            last_draw_ms = now_ms

        time.sleep_ms(10)


if __name__ == "__main__":
    try:
        main()
    finally:
        logging_stop()
