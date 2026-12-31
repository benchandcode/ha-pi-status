# Pi Status: LED + OLED

This is a **beta** release (`1.1.0-beta.2`).

## Prerequisites

- **Home Assistant OS:** Requires Supervisor. Not compatible with Home Assistant Container or Core-only installations. Requires a Supervisor version that provides apps with a Unix socket; this release uses that socket and disables the deprecated TCP API.
- **Hardware:** A 64-bit (aarch64) Raspberry Pi with a 40-pin header and an SD card (`mmcblk0`; USB/NVMe boot drives are not yet supported), one WS2812/WS2812B LED, and optionally one 128×32 SSD1306 I2C OLED display.

## Setup

[Enable SPI and I2C](https://github.com/benchandcode/ha-pi-status#enable-spi-and-i2c-on-home-assistant-os) in the host's boot configuration, load the `i2c-dev` kernel module, and reboot the whole host. Both `/dev/spidev0.0` and `/dev/i2c-1` must exist before installing, even if you only wire one device.

MQTT is recommended: install the Mosquitto broker add-on (or another MQTT broker registered with Supervisor) and configure Home Assistant's MQTT integration to create entities and control the add-on from Home Assistant. The LED and OLED still run locally without MQTT.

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

After changing options, save them and restart the add-on.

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

The add-on maps `/dev/spidev0.0` for the LED, `/dev/i2c-1` for the display, and `/dev/kmsg` to read kernel messages for SD card errors. Home Assistant API access provides Core status, the time zone and battery readings. The default Supervisor role provides network and add-on information. The add-on drops privileges after opening the devices and does not require Protection Mode to be disabled.

## Troubleshooting

- **Cannot open SPI device or the container fails to start:** Check that SPI is enabled and reboot the whole host, not just Home Assistant. Both `/dev/spidev0.0` and `/dev/i2c-1` should exist.
- **`/dev/i2c-1` is missing:** Both `dtparam=i2c_arm=on` and the `i2c-dev` module are required. Restart the add-on after fixing the host configuration.
- **LED does not light or shows wrong colors:** Connect to DIN, check the common ground, shorten the data wire, or add a level shifter. On a Raspberry Pi 4, check the core clock settings.
- **OLED not detected:** The log reports this once and the add-on retries every 10 seconds. Check the module's pin order and try address `0x3D`.
- **MQTT entities are missing:** Install a broker that registers its service with Supervisor, such as the Mosquitto broker add-on, and set up the MQTT integration. Check the add-on log.
- **Cannot read `/sys/block/mmcblk0/stat`:** This version monitors the SD card only. USB and NVMe drives cannot currently be selected.
- **LED flashes too often or not often enough:** Increase or decrease `burst_threshold_sectors`, or adjust `min_flash_interval`.

## Limitations

- One WS2812 LED and one 128×32 SSD1306 OLED.
- aarch64 only; tested on a Raspberry Pi 4.
- Activity monitoring is fixed to `mmcblk0`.

## Reporting problems

Open an issue at [GitHub Issues](https://github.com/benchandcode/ha-pi-status/issues). Include your Raspberry Pi model, Home Assistant OS and Core versions, and relevant add-on logs. Remove private information from logs and photos of the display before sharing them.

## License

MIT. The bundled font is BSD 2-Clause; see the bundled FONT-LICENSE file.
