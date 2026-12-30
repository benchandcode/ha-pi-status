#!/usr/bin/env python3
"""Single WS2812 status LED on Raspberry Pi SPI0 MOSI (GPIO10)."""
import colorsys
import math
import fcntl
import json
import logging
import os
import queue
import signal
import struct
import threading
import time
import urllib.error
import urllib.request

import paho.mqtt.client as mqtt
from oled import Display, SDMonitor, OLED_DEFAULTS, MESSAGE_TOPIC, MESSAGE_STATE

DEFAULTS = {
    "brightness": 30,
    "poll_interval": 0.5,
    "burst_threshold_sectors": 256,
    "min_flash_interval": 2.0,
    "flash_duration_ms": 120,
    "log_level": "info",
}
DEVICE = "/dev/spidev0.0"
STAT = "/sys/block/mmcblk0/stat"
BASE = "pi_status"
VERSION = "1.1.0-beta.1"
EFFECTS = ["Auto", "Solid", "Pulse", "Blink", "Rainbow"]
DEFAULTS.update(OLED_DEFAULTS)
log = logging.getLogger("pi_status")


def clamp(v):
    return max(0, min(255, int(round(float(v)))))


def encode(rgb):
    """Encode one GRB pixel: 2.4 MHz SPI, three SPI bits per LED bit."""
    r, g, b = (clamp(c) for c in rgb)
    bits = 0
    count = 0
    for value in (g, r, b):
        for shift in range(7, -1, -1):
            bits = (bits << 3) | (0b110 if (value >> shift) & 1 else 0b100)
            count += 3
    # 120 zero bytes = 400 microseconds low, enough to latch newer WS2812s.
    return bytes(120) + bits.to_bytes(count // 8, "big") + bytes(120)


def scaled(rgb, brightness):
    return tuple(clamp(c * brightness / 255) for c in rgb)


class Led:
    def __init__(self):
        self.fd = os.open(DEVICE, os.O_RDWR)
        self.last = None
        self.last_sent = 0.0

        def iow(nr, size):
            return (1 << 30) | (size << 16) | (ord("k") << 8) | nr

        try:
            fcntl.ioctl(self.fd, iow(1, 1), struct.pack("B", 0))
            fcntl.ioctl(self.fd, iow(3, 1), struct.pack("B", 8))
            fcntl.ioctl(self.fd, iow(4, 4), struct.pack("I", 2400000))
        except OSError:
            os.close(self.fd)
            raise

    def show(self, rgb, now):
        data = encode(rgb)
        # Periodic refresh lets a newly connected LED pick up the current color.
        if data != self.last or now - self.last_sent >= 5:
            written = os.write(self.fd, data)
            if written != len(data):
                raise OSError("Short write to SPI device")
            self.last = data
            self.last_sent = now

    def close(self):
        try:
            os.write(self.fd, encode((0, 0, 0)))
        finally:
            os.close(self.fd)


class DiskBursts:
    def __init__(self, opts):
        self.opts = opts
        self.prev = self.read()
        self.next_poll = 0.0
        self.last_flash = float("-inf")
        self.flash_until = 0.0
        self.read_failed = False
        self.flashes = 0
        self.last_delta = 0
        self.last_sample = None
        self.sample_seconds = float(opts["poll_interval"])

    @staticmethod
    def read():
        with open(STAT, "r", encoding="ascii") as f:
            fields = f.read().split()
        return int(fields[2]) + int(fields[6])

    def update(self, now):
        if now < self.next_poll:
            return False
        self.next_poll = now + float(self.opts["poll_interval"])
        self.sample_seconds = float(self.opts["poll_interval"]) if self.last_sample is None else max(0.001, now - self.last_sample)
        self.last_sample = now
        self.last_delta = 0
        try:
            current = self.read()
        except (OSError, ValueError, IndexError) as exc:
            if not self.read_failed:
                log.warning("Cannot read %s: %s", STAT, exc)
                self.read_failed = True
            self.prev = None
            return False
        if self.read_failed:
            log.info("Reading %s again", STAT)
            self.read_failed = False
        if self.prev is None:
            self.prev = current
            return False
        delta = max(0, current - self.prev)
        self.last_delta = delta
        self.prev = current
        if delta >= int(self.opts["burst_threshold_sectors"]) and (
            now - self.last_flash >= float(self.opts["min_flash_interval"])
        ):
            return True
        return False

    def trigger(self, now):
        self.last_flash = now
        self.flash_until = now + float(self.opts["flash_duration_ms"]) / 1000
        self.flashes += 1


class StatusLight:
    def __init__(self, opts):
        self.default_brightness = clamp(opts["brightness"])
        self.effect = "Auto"
        self.on = True
        self.rgb = (0, 0, 255)
        self.brightness = self.default_brightness
        self.changed_at = time.monotonic()

    @property
    def auto(self):
        return self.effect == "Auto"

    def set_auto(self):
        self.effect = "Auto"
        self.on = True
        self.rgb = (0, 0, 255)
        self.brightness = self.default_brightness
        self.changed_at = time.monotonic()

    def mode(self, mode):
        if mode == "Auto":
            self.set_auto()
        elif mode == "Manual":
            self.effect = "Solid"
            self.on = True
            self.changed_at = time.monotonic()
        else:
            raise ValueError("Unknown mode")

    def command(self, cmd):
        if not isinstance(cmd, dict):
            raise ValueError("Command must be a JSON object")
        state = str(cmd.get("state", "ON")).upper()
        if state == "OFF":
            self.on = False
            return
        if state != "ON":
            raise ValueError("Unknown state")

        effect = cmd.get("effect")
        if effect is not None and effect not in EFFECTS:
            raise ValueError("Unknown effect")
        color = None
        if "color" in cmd:
            c = cmd["color"]
            color = (clamp(c["r"]), clamp(c["g"]), clamp(c["b"]))
        brightness = clamp(cmd["brightness"]) if "brightness" in cmd else None

        if effect == "Auto":
            self.set_auto()
            return

        if (self.auto and (color is not None or effect is not None or brightness is not None)) or not self.auto:
            if effect is not None:
                if self.effect != effect or not self.on:
                    self.changed_at = time.monotonic()
                self.effect = effect
            elif self.auto:
                self.effect = "Solid"
                self.changed_at = time.monotonic()
            if color is not None:
                self.rgb = color
            if brightness is not None:
                self.brightness = max(1, brightness)
        self.on = True

    def state(self):
        return {
            "state": "ON" if self.on else "OFF",
            "color_mode": "rgb",
            "color": {"r": self.rgb[0], "g": self.rgb[1], "b": self.rgb[2]},
            "brightness": self.brightness,
            "effect": self.effect,
        }

    def render(self, now, flashing):
        if not self.on:
            return (0, 0, 0)
        t = now - self.changed_at
        if self.effect == "Auto":
            if flashing:
                return scaled((255, 255, 255), self.brightness)
            return scaled((0, 0, 255), self.brightness)
        if self.effect == "Pulse":
            level = 0.1 + 0.9 * (0.5 - 0.5 * math.cos(t * 2 * math.pi / 2.5))
            return scaled(self.rgb, self.brightness * level)
        if self.effect == "Blink":
            return scaled(self.rgb, self.brightness) if int(t * 2) % 2 == 0 else (0, 0, 0)
        if self.effect == "Rainbow":
            rgb = colorsys.hsv_to_rgb((t / 6.0) % 1.0, 1.0, 1.0)
            return scaled(tuple(c * 255 for c in rgb), self.brightness)
        return scaled(self.rgb, self.brightness)


def discovery():
    device = {
        "identifiers": [BASE],
        "name": "Pi Status: LED + OLED",
        "manufacturer": "Bench and Code",
        "model": "WS2812 and SSD1306 on Raspberry Pi",
        "sw_version": VERSION,
    }
    common = {
        "availability_topic": BASE + "/availability",
        "payload_available": "online",
        "device": device,
    }
    common["payload_not_available"] = "offline"
    light = dict(common)
    light.update({
        "name": None,
        "unique_id": BASE + "_light",
        "default_entity_id": "light.pi_status",
        "schema": "json",
        "command_topic": BASE + "/light/set",
        "state_topic": BASE + "/light/state",
        "supported_color_modes": ["rgb"],
        "brightness": True,
        "effect": True,
        "effect_list": EFFECTS,
        "icon": "mdi:led-on",
    })
    mode = dict(common)
    mode.update({
        "name": "Mode",
        "unique_id": BASE + "_mode",
        "default_entity_id": "select.pi_status_mode",
        "command_topic": BASE + "/mode/set",
        "state_topic": BASE + "/mode/state",
        "options": ["Auto", "Manual"],
        "icon": "mdi:led-outline",
    })
    return [
        ("homeassistant/light/" + BASE + "/config", light),
        ("homeassistant/select/" + BASE + "_mode/config", mode),
        ("homeassistant/text/pi_status_message/config", dict(common, **{
            "name": "Message",
            "unique_id": "pi_status_message",
            "default_entity_id": "text.pi_status_message",
            "command_topic": MESSAGE_TOPIC,
            "state_topic": MESSAGE_STATE,
            "min": 0,
            "max": 255,
            "mode": "text",
            "icon": "mdi:message-text",
        })),
        ("homeassistant/binary_sensor/pi_status_display/config", dict(common, **{
            "name": "Display",
            "unique_id": "pi_status_display",
            "default_entity_id": "binary_sensor.pi_status_display",
            "state_topic": BASE + "/display/state",
            "device_class": "connectivity",
            "payload_on": "ON",
            "payload_off": "OFF",
            "entity_category": "diagnostic",
        })),
    ]


def main():
    opts = dict(DEFAULTS)
    with open("/data/options.json", "r", encoding="utf-8") as f:
        opts.update(json.load(f))
    logging.basicConfig(
        level=getattr(logging, str(opts["log_level"]).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    stop = threading.Event()

    def on_signal(signum, frame):
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    token = os.environ.pop("SUPERVISOR_TOKEN", "")
    led = Led()
    try:
        disk = DiskBursts(opts)
    except (OSError, ValueError, IndexError) as exc:
        led.close()
        log.error("Cannot read %s: %s", STAT, exc)
        return 1

    display = Display(opts, token, stop, sd_factory=SDMonitor)

    # Only startup needs root, to open the root-owned devices.
    if os.geteuid() == 0:
        os.setgroups(display.sd.groups())
        os.setgid(65534)
        os.setuid(65534)
    log.info("Opened %s and %s; running as uid %d", DEVICE, STAT, os.geteuid())

    light = StatusLight(opts)
    events = queue.Queue(maxsize=200)
    lock = threading.Lock()
    holder = {"client": None}

    def put(item):
        try:
            events.put_nowait(item)
        except queue.Full:
            pass

    def mqtt_worker():
        while not stop.is_set():
            try:
                req = urllib.request.Request(
                    "http://supervisor/services/mqtt",
                    headers={"Authorization": "Bearer " + token},
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    svc = json.load(resp)["data"]
                break
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    log.error("Supervisor denied MQTT service access (HTTP %d); MQTT disabled", exc.code)
                    return
                log.warning("MQTT service unavailable (HTTP %d); retrying", exc.code)
            except (OSError, ValueError, KeyError) as exc:
                log.warning("MQTT service unavailable (%s); retrying", type(exc).__name__)
            stop.wait(5)
        else:
            return

        if hasattr(mqtt, "CallbackAPIVersion"):
            client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id="pi_status_local",
            )
        else:  # Paho MQTT 1.x, as shipped by some Alpine releases
            client = mqtt.Client(client_id="pi_status_local")
        if svc.get("username"):
            client.username_pw_set(svc["username"], svc.get("password"))
        if svc.get("ssl"):
            client.tls_set()
        client.will_set(BASE + "/availability", "offline", qos=1, retain=True)
        client.reconnect_delay_set(min_delay=1, max_delay=30)

        def on_connect(c, userdata, flags, reason_code, properties=None):
            failed = reason_code.is_failure if hasattr(reason_code, "is_failure") else reason_code != 0
            if failed:
                log.error("MQTT connection refused: %s", reason_code)
                return
            c.subscribe([
                (BASE + "/light/set", 1),
                (BASE + "/mode/set", 1),
                (MESSAGE_TOPIC, 1),
                ("homeassistant/status", 1),
            ])
            log.info("Connected to MQTT broker")
            put(("rediscover", ""))

        def on_disconnect(c, userdata, *args):
            if not stop.is_set():
                log.warning("MQTT disconnected; reconnecting")

        def on_message(c, userdata, msg):
            if msg.topic != "homeassistant/status" and msg.retain:
                return
            try:
                put((msg.topic, msg.payload.decode("utf-8")))
            except UnicodeDecodeError:
                log.warning("Ignored non-text MQTT command")

        client.on_connect = on_connect
        client.on_disconnect = on_disconnect
        client.on_message = on_message
        with lock:
            if stop.is_set():
                return
            holder["client"] = client
            client.connect_async(svc["host"], int(svc["port"]), keepalive=30)
            client.loop_start()

    worker = threading.Thread(target=mqtt_worker, daemon=True)

    def publish(announce=False):
        with lock:
            c = holder["client"]
        if c is None or not c.is_connected():
            return
        if announce:
            for topic, payload in discovery():
                c.publish(topic, json.dumps(payload), qos=1, retain=True)
            c.publish(BASE + "/availability", "online", qos=1, retain=True)
        c.publish(BASE + "/light/state", json.dumps(light.state()), qos=1, retain=True)
        c.publish(BASE + "/mode/state", "Auto" if light.auto else "Manual", qos=1, retain=True)
        with display.lock:
            message = display.message
        c.publish(MESSAGE_STATE, message, qos=1, retain=True)
        c.publish(BASE + "/display/state", "ON" if display.connected else "OFF", qos=1, retain=True)

    exit_code = 0
    try:
        led.show(light.render(time.monotonic(), False), time.monotonic())
        worker.start()
        display.start()
        last_connected = display.connected
        next_stats = time.monotonic() + 300
        reported_flashes = 0
        while not stop.is_set():
            now = time.monotonic()
            changed = False
            announce = False
            while True:
                try:
                    topic, payload = events.get_nowait()
                except queue.Empty:
                    break
                try:
                    if topic == "rediscover" or (topic == "homeassistant/status" and payload == "online"):
                        announce = True
                    elif topic == BASE + "/light/set":
                        previous = dict(light.__dict__)
                        try:
                            light.command(json.loads(payload))
                        except Exception:
                            light.__dict__.update(previous)
                            raise
                        disk.flash_until = 0
                        changed = True
                    elif topic == MESSAGE_TOPIC:
                        display.set_message(payload)
                        changed = True
                    elif topic == BASE + "/mode/set":
                        light.mode(payload)
                        disk.flash_until = 0
                        changed = True
                except (ValueError, KeyError, TypeError, OverflowError):
                    log.warning("Ignored invalid command on %s", topic)
            if display.expire_message():
                changed = True
            if display.connected != last_connected:
                last_connected = display.connected
                changed = True
            if announce or changed:
                publish(announce)

            sample = now >= disk.next_poll
            burst = disk.update(now)
            if burst and light.auto and light.on:
                disk.trigger(now)
                log.debug("Disk burst flash")
            if sample:
                display.record_disk(disk.last_delta, disk.sample_seconds, burst)
            led.show(light.render(now, now < disk.flash_until), now)

            if now >= next_stats:
                if disk.flashes != reported_flashes:
                    log.info("Disk activity flashes in the last 5 minutes: %d", disk.flashes - reported_flashes)
                    reported_flashes = disk.flashes
                next_stats = now + 300
            stop.wait(0.03)
    except Exception:
        log.exception("Pi Status add-on failed")
        exit_code = 1
    finally:
        stop.set()
        try:
            led.close()
            log.info("LED turned off")
        except OSError as exc:
            log.error("Could not turn LED off: %s", exc)
            exit_code = 1
        for thread in display.threads:
            if thread.name == "oled":
                thread.join(timeout=2)
        with lock:
            c = holder["client"]
            holder["client"] = None
        if c is not None:
            try:
                if c.is_connected():
                    info = c.publish(BASE + "/availability", "offline", qos=1, retain=True)
                    info.wait_for_publish(timeout=2)
                c.disconnect()
                c.loop_stop()
            except Exception as exc:
                log.warning("MQTT shutdown: %s", type(exc).__name__)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
