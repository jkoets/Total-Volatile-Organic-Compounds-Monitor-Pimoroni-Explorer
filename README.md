Total Volatile Organic Compounds Monitor  -  Pimoroni Explorer (RP2350) & Waveshare TVOC Sensor
-------------------------------------------------------------------
This project was so that I could check out the sensor and have something easy to carry around to test the air in different locations.
The TVOC gas sensor module is specifically designed to accurately measure the concentration of TVOC (Total Volatile Organic Compounds) gas in the environment, providing an efficient tool for air quality assessment.
The Pimoroni Explorer is a great little "electronic adventure playground for physical computing", that uses the RP2350 chip. I used it for this as it's got everything I needed on it: a little breadboard, a very nice screen, it's colorful and fun to look at, and it was sitting on my desk within reach. 

Noted below, but I'll point out specific to the Explorer: you need to connect the vcc and ground to the Explorer's Servo +5v and GND pins, not the vcc and GND on the GPIO block, as you'll only get 3.3V there. The sensor has a heater, and needs the extra power. 

Displays live TVOC / CO2 / CH2O readings on the Explorer's 320x240 LCD, with a 60-second sparkline and peak tracker so you can walk around and see spikes happen in different rooms.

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

Info on the sensor: https://www.waveshare.com/wiki/TVOC_Sensor
Info on the Explorer: https://shop.pimoroni.com/products/explorer?variant=42092697845843

If you're not getting any data from the sensor, make sure you don't have TXD and RXD mixed up.
I renamed the python file to main.py before I put it on the Explorer  so it would boot right up, bypassing the menu. (Rename the menu to main2.py or something, and you can change it back later when you want the menu back.)

![TVOC Monitor in action](Screenshot_tvoc.png)