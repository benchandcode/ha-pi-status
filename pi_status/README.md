# Pi Status: LED + OLED

A single WS2812 LED on SPI and a 128×32 SSD1306 OLED on I2C that show the status of your Raspberry Pi running Home Assistant OS.

- Blue LED with white flashes on SD card activity, plus manual colors and effects.
- Rotating display pages for Home Assistant, network address, system load and SD card activity.
- Alerts for system, add-on, SD card and battery problems.
- Messages and LED control through MQTT discovery.

![OLED pages with example data](images/preview.png)

**Beta software.** Enable SPI and I2C before installing. See the [full setup guide](https://github.com/benchandcode/ha-pi-status#readme) for parts, wiring and host configuration.
