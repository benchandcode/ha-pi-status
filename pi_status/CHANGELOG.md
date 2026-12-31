# Changelog

All notable changes to this project are documented here.

## [1.1.0-beta.2] - 2026-12-31

### Changed

- Use the Supervisor Unix socket for Supervisor, Home Assistant and MQTT service API requests, replacing the deprecated TCP connection with `SUPERVISOR_TOKEN`.
- Disable TCP access to the Supervisor API with `supervisor_api_tcp: false`.

## [1.1.0-beta.1] - 2026-12-29

### Added

- First public beta, with add-on slug `pi_status`.
- WS2812 status LED over SPI, with blue idle color, white SD card activity flashes, and MQTT control.
- SSD1306 128×32 OLED with rotating status pages, alerts, custom messages and night mode.
- Configurable low-battery threshold and optional custom low-battery entity.
