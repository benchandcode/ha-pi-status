#!/usr/bin/env python3
"""Hardware-free tests. Run with: python3 -m unittest discover -s tests -v"""
import datetime
import importlib.util
import json
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pi_status"))

if importlib.util.find_spec("paho") is None:
    sys.modules["paho"] = types.ModuleType("paho")
    sys.modules["paho.mqtt"] = types.ModuleType("paho.mqtt")
    sys.modules["paho.mqtt.client"] = types.ModuleType("paho.mqtt.client")
    sys.modules["paho.mqtt"].client = sys.modules["paho.mqtt.client"]

import app
import oled


def decode(data):
    bits = "".join(f"{b:08b}" for b in data[120:-120])
    stream = "".join("1" if bits[i:i + 3] == "110" else "0" for i in range(0, 72, 3))
    return tuple(int(stream[i:i + 8], 2) for i in range(0, 24, 8))


def make_display():
    opts = dict(app.DEFAULTS)
    with patch("oled.os.open", side_effect=FileNotFoundError("no hardware")):
        d = oled.Display(opts, "", threading.Event())
    now = time.monotonic()
    d.monitor.started = now - 300
    d.monitor.data.update(
        ha="RUNNING", version="2026.12.2", ip="192.168.1.50",
        interface="end0", timezone="UTC",
    )
    return d


class LedTests(unittest.TestCase):
    def test_encoding(self):
        self.assertEqual(decode(app.encode((1, 2, 3))), (2, 1, 3))
        self.assertEqual(decode(app.encode((0, 0, 255))), (0, 0, 255))

    def test_controls(self):
        s = app.StatusLight(app.DEFAULTS)
        self.assertEqual(s.render(0, False), (0, 0, 30))
        self.assertEqual(s.render(0, True), (30, 30, 30))
        s.command({"state": "ON", "color": {"r": 255, "g": 0, "b": 0}, "brightness": 50})
        self.assertFalse(s.auto)
        self.assertEqual(s.render(0, False), (50, 0, 0))
        s.command({"state": "ON", "effect": "Rainbow"})
        s.command({"state": "OFF"})
        self.assertEqual(s.render(0, False), (0, 0, 0))
        s.command({"state": "ON"})
        self.assertTrue(s.on)
        self.assertEqual(s.effect, "Rainbow")
        s.command({"state": "ON", "effect": "Auto"})
        self.assertTrue(s.auto)
        s.mode("Manual")
        self.assertFalse(s.auto)
        s.mode("Auto")
        self.assertTrue(s.auto)

    def test_disk_bursts(self):
        counter = [0]
        with patch.object(app.DiskBursts, "read", staticmethod(lambda: counter[0])):
            d = app.DiskBursts(app.DEFAULTS)
            out = []
            for i, delta in enumerate([0, 100, 256, 300, 300, 300, 0, 256]):
                counter[0] += delta
                now = i * 0.5 + 0.01
                burst = d.update(now)
                if burst:
                    d.trigger(now)
                out.append(burst)
        self.assertEqual(out, [False, False, True, False, False, False, False, True])

    def test_discovery(self):
        data = app.discovery()
        json.dumps(data)
        entities = {payload["default_entity_id"] for _, payload in data}
        self.assertEqual(entities, {
            "light.pi_status", "select.pi_status_mode",
            "text.pi_status_message", "binary_sensor.pi_status_display",
        })
        for topic, payload in data:
            self.assertTrue(topic.startswith("homeassistant/"))
            self.assertEqual(payload["availability_topic"], "pi_status/availability")

    def test_config_matches_code(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is not installed")
        cfg = yaml.safe_load((ROOT / "pi_status" / "config.yaml").read_text())
        self.assertEqual(cfg["version"], app.VERSION)
        self.assertEqual(cfg["options"], app.DEFAULTS)
        self.assertEqual(set(cfg["options"]), set(cfg["schema"]))


class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.d = make_display()

    def test_render_pages(self):
        for i in range(64):
            self.d.record_disk(i * 10, 0.5, i % 10 == 0)
        for page in ("ha", "network", "system", "disk", "alert"):
            canvas, actual = self.d.render(time.monotonic(), page)
            self.assertEqual(actual, page)
            self.assertEqual(len(canvas.packed()), 512)

    def test_messages_alerts_and_night(self):
        d = self.d
        d.monitor.data["addons"] = [{"name": "Example add-on", "state": "error"}]
        with patch("oled.read_text", side_effect=lambda path: "1000 0" if path == "/proc/uptime" else "0"):
            d.set_message("Print finished")
            self.assertEqual(d.render(time.monotonic())[1], "message")
            d.set_message("")
            self.assertEqual(d.render(time.monotonic())[1], "alert")
        d.set_message(json.dumps({"message": "test", "timeout": 0.001}))
        time.sleep(0.01)
        self.assertTrue(d.expire_message())
        self.assertEqual(d.message, "")
        d.set_message(json.dumps({"message": "keep", "timeout": 0}))
        self.assertFalse(d.expire_message())
        self.assertTrue(d.night(datetime.datetime(2026, 1, 1, 23, 0)))
        self.assertTrue(d.night(datetime.datetime(2026, 1, 1, 6, 59)))
        self.assertFalse(d.night(datetime.datetime(2026, 1, 1, 7, 0)))

    def test_sd_and_battery_alerts(self):
        self.assertTrue(oled.SD_ERROR.search("I/O error, dev mmcblk0, sector 1234 op 0x0:(READ)"))
        self.assertFalse(oled.SD_ERROR.search("mmc0: Got data interrupt"))
        snapshot = {"batteries": [["Remote Sensor", 18]], "battery_list": None}
        self.assertEqual(oled.battery_alerts(snapshot), [("Low battery", "Remote Sensor: 18%")])
        self.assertEqual(oled.battery_alerts(snapshot, 10), [])
        self.assertEqual(oled.battery_alerts({"batteries": [], "battery_list": "Front Sensor"}, 20),
                         [("Low battery", "Front Sensor")])

    def test_template_options(self):
        default = oled.ha_template(app.DEFAULTS)
        self.assertIn("'battery_list': None", default)
        self.assertNotIn("__BATTERY_", default)
        custom = oled.ha_template({"battery_threshold": 15, "battery_list_entity": "sensor.example_batteries"})
        self.assertIn("< 15", custom)
        self.assertIn("states('sensor.example_batteries')", custom)
        with self.assertLogs("pi_status", level="WARNING"):
            bad = oled.ha_template({"battery_list_entity": "sensor.x') }}"})
        self.assertIn("'battery_list': None", bad)

    def test_missing_display(self):
        d = self.d
        t = threading.Thread(target=d.run)
        t.start()
        time.sleep(0.2)
        try:
            self.assertTrue(t.is_alive())
            self.assertFalse(d.connected)
        finally:
            d.stop.set()
            t.join(2)


if __name__ == "__main__":
    unittest.main()
