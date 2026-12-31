FROM ghcr.io/home-assistant/base:3.25-2026.12.0

ARG BUILD_VERSION
ARG BUILD_ARCH

LABEL \
  io.hass.version="1.1.0-beta.2" \
  io.hass.type="app" \
  io.hass.name="Pi Status: LED + OLED" \
  io.hass.arch="aarch64"

RUN apk add --no-cache python3 py3-paho-mqtt tzdata

LABEL \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.source="https://github.com/benchandcode/ha-pi-status"

COPY LICENSE /app/LICENSE
COPY app.py oled.py supervisor_api.py font.json FONT-LICENSE /app/

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

ENTRYPOINT []
CMD ["/usr/bin/python3", "-u", "/app/app.py"]
