# Air Quality Monitor
### Pimoroni Explorer (RP2350), Waveshare TVOC Sensor & Pimoroni Multi-Sensor Stick

A portable, multi-page air quality station. Carry it room to room and watch TVOC, CO2, temperature, humidity, and pressure update live on the Explorer's display.

**Sensors:**
- **Waveshare TVOC Sensor** (UART) — TVOC / CO2 / CH2O / air quality level
- **Pimoroni Multi-Sensor Stick** (I2C) — temperature / humidity / pressure (BME280) + lux / proximity (LTR559)

## Wiring

### TVOC Sensor (6-pin Waveshare cable -> Explorer)

**Note:** Connect VCC and GND to the Explorer's Servo +5V and GND pins, not the GPIO block — you'll only get 3.3V there. The sensor has a heater and needs the extra power.

```
Sensor VCC   (pin 1) -> Explorer 5V
Sensor GND   (pin 2) -> Explorer GND
Sensor TXD   (pin 3) -> Explorer GP1   (UART0 RX)
Sensor RXD   (pin 4) -> Explorer GP0   (UART0 TX)
Sensor RST   (pin 5) -> leave unconnected
Sensor ALM   (pin 6) -> leave unconnected (optional TVOC>2ppm alarm)
```

The sensor's logic level is 3.3V, but VCC **must** be 5V (drives the heater). The TX/RX lines are safe for the RP2350 at 3.3V.

### Multi-Sensor Stick

Just plug it into either Qw/ST connector on the Explorer via the JST-SH cable. No additional wiring needed.

## Pages

**Page 1 — TVOC Dashboard:** Live TVOC / CO2 / CH2O readings, air quality level bar, 60-second sparkline, and peak tracker.

**Page 2 — Environment:** Temperature, humidity, and pressure with plain-English descriptions (e.g. "comfortable", "fair"), plus a temperature sparkline.

**Page 3 — Light:** Lux reading with description (e.g. "indoor", "daylight"), proximity bar, and a log-scale lux sparkline. Useful for checking how light levels change across rooms.

## Controls

| Button | Action |
|--------|--------|
| **X** | Previous page |
| **Y** | Next page |
| **A** | Reset peak + sparkline on current page |
| **B** | Toggle CSV logging on/off |

## Logging

Press **B** to start logging. The monitor writes one CSV row every 5 seconds to `/aq_log.csv` on the Explorer's internal storage. Sessions accumulate (file is appended, not overwritten). A `warmup` flag is included in each row so you can filter out the first 2 minutes of unreliable TVOC readings in your analysis.

Retrieve the file via Thonny's Files pane — drag it from the Explorer to your computer.

CSV columns: `elapsed_s, warmup, tvoc_ppm, co2_ppm, ch2o_ppb, level, temp_c, humidity_pct, pressure_hpa, lux, proximity`

## Sensor Protocol (TVOC)

Sensor defaults: 115200 8N1, active upload mode at 1 Hz. No commands required to get data — the sensor streams 11-byte frames on its own.

```
Frame layout (active mode, 11 bytes):
    [0]       0xFE        frame header
    [1]       air level   1=excellent 2=good 3=medium 4=poor
    [2]       reserved
    [3..4]    CO2  high/low byte  -> ppm = (H*256 + L)
    [5..6]    CH2O high/low byte  -> ppb = (H*256 + L)
    [7..8]    TVOC high/low byte  -> ppm = (H*256 + L) / 1000
    [9]       checksum = sum(bytes[3:9]) & 0xFF  (per Waveshare API)
    [10]      0x16        frame footer
```

Startup time is ~120s per the datasheet — the sensor is already streaming frames during this window, but readings aren't reliable yet. The display shows a warmup countdown and dims the TVOC number until it's done.

## Links

- [Waveshare TVOC Sensor](https://www.waveshare.com/wiki/TVOC_Sensor)
- [Pimoroni Explorer](https://shop.pimoroni.com/products/explorer?variant=42092697845843)
- [Pimoroni Multi-Sensor Stick](https://shop.pimoroni.com/products/multi-sensor-stick)

## Tips

If you're not getting any data from the TVOC sensor, make sure you don't have TXD and RXD mixed up.

You can rename the script to `main.py` on the Explorer so it boots straight into the monitor, bypassing the menu. (Rename the existing `main.py` to `main2.py` first so you can swap back later.)

---

![Air Quality Monitor in action](Screenshot_tvoc.png)
