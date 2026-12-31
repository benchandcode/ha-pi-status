# Pi Status: LED + OLED

> **Beta:** Version 1.1.0-beta.2 is an experimental release. Expect rough edges and possible changes to options or entities. It has been run on a Raspberry Pi 4 with 64-bit Home Assistant OS.

Drive a single WS2812 status LED and a 128×32 SSD1306 OLED display from a Raspberry Pi running Home Assistant OS. The LED is blue while the add-on is running and flashes white on SD card activity. The OLED rotates through system information and shows alerts and messages. Both are controllable from Home Assistant through MQTT discovery.

![OLED pages rendered with example data](pi_status/images/preview.png)

*Rendered by the add-on's display code using example data.*

## Why this exists

Home Assistant decided to remove GPIO integrations from Home Assistant Core in [ADR-0019](https://github.com/home-assistant/architecture/blob/master/adr/0019-GPIO.md). This add-on brings a simple local status indicator to Home Assistant OS. It writes directly to the Linux SPI and I2C device files, without requiring the user to install packages on the host.

Normal operation does not need host root access or disabled Protection Mode. The add-on receives only the specific devices it needs, and drops to an unprivileged user after opening them. The one-time bus setup described below does require changing the host configuration.

## Prerequisites

Complete these steps before installing the add-on.

- [ ] **Home Assistant OS:** Requires Supervisor. Not compatible with Home Assistant Container or Core-only installations. Requires a Supervisor version that provides apps with a Unix socket; this release uses that socket and disables the deprecated TCP API.
- [ ] **Hardware:** A 64-bit (aarch64) Raspberry Pi with a 40-pin header and an SD card (`mmcblk0`; USB/NVMe boot drives are not yet supported), one WS2812/WS2812B LED, and optionally one 128×32 SSD1306 I2C OLED display.
- [ ] **Host buses:** [Enable SPI and I2C](#enable-spi-and-i2c-on-home-assistant-os) in the boot configuration, load the `i2c-dev` kernel module, and reboot the whole host. Both `/dev/spidev0.0` and `/dev/i2c-1` must exist before installing, even if you only wire one device.
- [ ] **MQTT (recommended):** The Mosquitto broker add-on (or another MQTT broker registered with Supervisor) and the Home Assistant MQTT integration, to create entities and control the add-on from Home Assistant. The LED and OLED still run locally without MQTT.

## Compatibility and additional parts

The add-on was tested on a Raspberry Pi 4 Model B. Other 64-bit Raspberry Pi models have not been tested; 32-bit ARM is not currently supported. The add-on exits if it cannot open the LED's SPI device or read the SD card statistics. The OLED can be absent or disabled.

You'll also need female-to-female or other suitable jumper wires. An optional 74AHCT125 level shifter or buffer, a resistor and a capacitor can improve the LED connection; see [Wiring](#wiring).

Displays with other controllers, such as SH1106, and 128×64 displays are not supported.

## Wiring

Shut down and unplug the Raspberry Pi before changing any wiring. The numbers below are physical header pins, not GPIO numbers.

| Device connection | Raspberry Pi physical pin | Signal |
| --- | --- | --- |
| WS2812 DIN | 19 | GPIO10 / SPI0 MOSI |
| WS2812 5V | 2 or 4 | 5 V |
| WS2812 GND | 6 | Ground |
| SSD1306 VCC | 1 | 3.3 V |
| SSD1306 GND | 9 | Ground |
| SSD1306 SDA | 3 | GPIO2 / I2C1 SDA |
| SSD1306 SCL | 5 | GPIO3 / I2C1 SCL |

Check the labels on your OLED board: the order of VCC, GND, SDA and SCL varies between manufacturers. Connect to **DIN**, not DOUT, on the LED.

- **Level shifting:** Raspberry Pi GPIO uses 3.3 V logic. A WS2812 powered at 5 V typically needs a high input of at least 0.7 × its supply voltage (3.5 V at 5 V). A short, direct 3.3 V connection often works, but a 5 V-capable buffer such as a 74AHCT125 is more reliable. An optional 300–470 Ω resistor in series with DIN, close to the LED, helps reduce signal ringing.
- **Current:** One WS2812 draws up to about 60 mA at full-brightness white. The default brightness is low. A single LED can be powered from the Pi's 5 V pin with an adequate Pi power supply. Power longer strips from a separate 5 V supply and connect its ground to the Pi's ground. An optional capacitor, for example 100–1000 µF rated above 5 V, across the LED's power and ground smooths power-up.
- **OLED voltage:** Power the OLED from 3.3 V. Most of these modules draw only a few tens of milliamps or less. The Pi's I2C pins are not 5 V tolerant, and many modules have pull-up resistors to VCC. If your module requires 5 V, use an I2C-compatible bidirectional level shifter.
- Only one OLED is supported. Most of these displays use address `0x3C`; some can be set to `0x3D`.

## Enable SPI and I2C on Home Assistant OS

Enabling the buses changes the host's boot configuration. This add-on cannot do that itself. The normal Terminal & SSH add-on also does not provide host root access by default.

**Back up Home Assistant first. Make these changes at your own risk;** an incorrect boot configuration can prevent the Pi from starting.

### Required settings

Append the following to the end of `config.txt` on the boot partition:

```ini
[all]
dtparam=spi=on
dtparam=i2c_arm=on
dtparam=i2c_arm_baudrate=400000

[pi4]
core_freq=500
core_freq_min=500

[all]
```

The baud rate is optional; omit it to use the default I2C speed. The fixed core clock keeps SPI timing stable on the Raspberry Pi 4. Other models may not need it.

The `i2c-dev` kernel module must also load at boot to create `/dev/i2c-1`. Create a module file containing this single line:

```text
i2c-dev
```

### Option A: edit the SD card offline

1. Shut down Home Assistant and unplug the Pi.
2. Remove the SD card and insert it into another computer. Open the first partition, which is FAT-formatted and usually labeled `hassos-boot`.
3. Back up `config.txt`, then append the settings above.
4. For I2C, create a file `CONFIG/modules/rpi-i2c.conf` on the same boot partition containing `i2c-dev`. Use Unix (LF) line endings. On the next boot, Home Assistant OS imports this folder into `/etc/modules-load.d` and deletes the imported `CONFIG` folder.
5. Safely eject the card, put it back in the Pi, and power on.

**Warning:** Imported module configuration replaces the existing `/etc/modules-load.d` contents. If you already load other modules, include all of their configuration files. Follow the [Home Assistant OS configuration documentation](https://developers.home-assistant.io/docs/operating-system/configuration), which also describes importing modules from a USB drive labeled `CONFIG`. Import rules can change between OS versions.

### Option B: HassOS I2C Configurator

The third-party [HassOS Configurator](https://github.com/adamoutler/HassOSConfigurator) repository includes **HassOS I2C Configurator**, which enables I2C through a privileged add-on. Review its source before using it, since it needs broad access to the host.

1. Add `https://github.com/adamoutler/HassOSConfigurator` to the add-on store and install HassOS I2C Configurator.
2. Follow its [community instructions](https://community.home-assistant.io/t/add-on-hassos-i2c-configurator/264167). Its original instructions disable Protection Mode, run the add-on, and require host reboots.
3. Uninstall that configurator when finished.

This configurator only enables **I2C**. SPI and any core clock settings still need to be added to `config.txt` by another method. It is an older project and may not work on current Home Assistant OS releases.

### Option C: host shell

If you already have access to the [Home Assistant OS debug host shell](https://developers.home-assistant.io/docs/operating-system/debugging/), back up and edit `/mnt/boot/config.txt`, create `/etc/modules-load.d/rpi-i2c.conf` containing `i2c-dev`, and reboot the host. Close any temporary host access afterwards.

### Check the result

After a full host reboot, use **Settings → System → Hardware → All hardware** in Home Assistant to confirm that both `/dev/spidev0.0` and `/dev/i2c-1` exist.

## Install

1. Complete the [Prerequisites](#prerequisites).
2. Go to **Settings → Add-ons → Add-on Store**. In newer Home Assistant versions this is **Settings → Apps → Install app**.
3. Open the menu in the top-right corner and choose **Repositories**.
4. Add `https://github.com/benchandcode/ha-pi-status` and close the dialog.
5. Find **Pi Status: LED + OLED** under Bench and Code Home Assistant Add-ons, install it, and start it. The first installation builds the container on the Pi and can take several minutes.

[![Add this repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fbenchandcode%2Fha-pi-status)

No prebuilt image is used; Supervisor builds the add-on locally.

If you are replacing an earlier local development copy named `neopixel_status`, stop and remove that copy before starting this one. This public add-on uses the separate slug `pi_status`, so it installs as a separate add-on. Only one copy should drive the same hardware.

## Entities and messages

| Entity | Description |
| --- | --- |
| `light.pi_status` | RGB LED with brightness control and Auto, Solid, Pulse, Blink and Rainbow effects. |
| `select.pi_status_mode` | **Auto** for automatic status, or **Manual** for a solid color. |
| `text.pi_status_message` | Show a message of up to 255 characters. Clear the value to remove it. |
| `binary_sensor.pi_status_display` | Diagnostic sensor showing whether the OLED is responding. |

In **Auto** mode the LED is blue and flashes white on a burst of SD card activity. The burst threshold hides the many small writes that an SD card makes during normal operation. Choosing another effect or setting a color or brightness switches to manual control. Select the **Auto** effect or set the mode to **Auto** to return to automatic status. Restarting the add-on also returns it to Auto.

These are the default entity IDs. Home Assistant may add a suffix if an ID is already in use.

Set `text.pi_status_message` from an automation, for example:

```yaml
actions:
  - action: text.set_value
    target:
      entity_id: text.pi_status_message
    data:
      value: "Print finished"
```

For a custom duration, publish JSON to the MQTT topic `pi_status/message/set`:

```yaml
actions:
  - action: mqtt.publish
    data:
      topic: pi_status/message/set
      payload: '{"message": "Washing machine done", "timeout": 60}'
```

The display uses a basic Latin font. Other characters are converted to ASCII where possible or shown as `?`.

## Display pages

| Page | Contents |
| --- | --- |
| `ha` | Home Assistant Core status and version, and Raspberry Pi uptime. |
| `network` | The Pi's IPv4 address and network interface. |
| `system` | CPU temperature, CPU usage, load average and memory usage. |
| `disk` | Scrolling graph of SD card activity. Vertical marks indicate bursts above the flash threshold. |
| Alerts | Interrupt the rotation for an unresponsive Home Assistant, new SD card I/O errors, failed or stopped automatic add-ons, and low batteries. |
| Messages | Show text sent from Home Assistant or MQTT. Messages take priority over normal pages and most alerts. |

During night hours the display dims and shifts slightly to reduce OLED burn-in.

## Options and defaults

| Option | Default | Description |
| --- | --- | --- |
| `brightness` | `30` | Default LED brightness, 1–255. |
| `poll_interval` | `0.5` | Seconds between SD card activity samples, 0.1–10. |
| `burst_threshold_sectors` | `256` | Combined 512-byte sectors read and written in one sample that trigger a flash. 256 sectors is 128 KiB. |
| `min_flash_interval` | `2.0` | Minimum seconds between automatic flashes. |
| `flash_duration_ms` | `120` | Length of each white flash, 20–1000 ms. |
| `log_level` | `info` | `debug`, `info`, `warning` or `error`. |
| `display_enabled` | `true` | Use the OLED display. |
| `display_address` | `"0x3C"` | I2C address: `"0x3C"` or `"0x3D"`. |
| `page_interval` | `5.0` | Seconds per page, 1–120. |
| `display_contrast` | `80` | Daytime OLED contrast, 0–255. |
| `enabled_pages` | `[ha, network, system, disk]` | Pages to show, in rotation order. An empty list leaves the screen blank unless there is an alert or message. |
| `display_rotation` | `"0"` | `"0"` or `"180"` to flip the display. |
| `screen_saver` | `dim_and_shift` | Night behavior: `dim_and_shift`, `dim`, `shift` or `off`. |
| `night_start` | `"22:00"` | Start of night mode in Home Assistant's time zone, 24-hour `HH:MM`. |
| `night_end` | `"07:00"` | End of night mode. Set both times to the same value to disable night mode. |
| `night_contrast` | `5` | Maximum contrast during night mode when dimming. |
| `message_timeout` | `30` | Seconds to show a message. `0` keeps it until cleared. |
| `ignored_addons` | `[]` | Slugs of add-ons to exclude from add-on alerts. |
| `alert_manual_addons` | `false` | Also alert when an add-on set to manual startup is stopped. Add-ons in an error state always raise an alert unless ignored. |
| `sd_alert_minutes` | `30` | Minutes to show an SD card error alert after the most recent error. |
| `battery_threshold` | `20` | Alert for batteries below this percentage. `0` disables automatic low-battery detection. |
| `battery_list_entity` | `""` | Optional Home Assistant entity whose state lists additional low batteries, such as a template sensor. Leave empty to disable. |

## Permissions

| Access | Purpose |
| --- | --- |
| `/dev/spidev0.0` | Send data to the LED. |
| `/dev/i2c-1` | Send data to the OLED. |
| `/dev/kmsg` | Read kernel messages to detect SD card errors. The add-on opens it read-only. |
| Home Assistant API | Read Core status, time zone and battery sensors. |
| Supervisor API, default role | Read network information and add-on status. |
| MQTT service | Receive broker connection details automatically. The LED and display continue working locally if MQTT is unavailable. |

## Tests

The tests do not require hardware:

```sh
python3 -m unittest discover -s tests -v
```

With Pillow installed, `python3 tests/render_preview.py` regenerates the documentation images using example data.

See [pi_status/DOCS.md](pi_status/DOCS.md) for troubleshooting.

## License

[MIT](LICENSE), copyright 2026 Bench and Code. The bundled bitmap font comes from Adafruit GFX and is distributed under the BSD 2-Clause license; see [pi_status/FONT-LICENSE](pi_status/FONT-LICENSE).
