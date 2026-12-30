"""128x32 SSD1306 I2C status display and background monitoring."""
import collections
import datetime
import errno
import fcntl
import json
import logging
import math
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import urllib.parse

log = logging.getLogger("pi_status")
I2C_DEVICE = "/dev/i2c-1"
I2C_SLAVE = 0x0703
MESSAGE_TOPIC = "pi_status/message/set"
MESSAGE_STATE = "pi_status/message/state"

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "font.json"), encoding="utf-8") as _f:
    FONT = json.load(_f)

OLED_DEFAULTS = {
    "display_enabled": True,
    "display_address": "0x3C",
    "page_interval": 5.0,
    "display_contrast": 80,
    "enabled_pages": ["ha", "network", "system", "disk"],
    "display_rotation": "0",
    "screen_saver": "dim_and_shift",
    "night_start": "22:00",
    "night_end": "07:00",
    "night_contrast": 5,
    "message_timeout": 30,
    "ignored_addons": [],
    "alert_manual_addons": False,
    "sd_alert_minutes": 30,
    "battery_threshold": 20,
    "battery_list_entity": "",
}

def normalize(text):
    out = []
    for ch in str(text):
        if ch == "\n" or ch == "°":
            out.append(ch)
        elif 32 <= ord(ch) < 127:
            out.append(ch)
        elif ch in "\r\t":
            out.append(" ")
        else:
            ascii_ch = unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode()
            out.append(ascii_ch if ascii_ch else "?")
    return "".join(out)


def glyph(ch):
    cols = list(FONT.get(ch, FONT["?"]))
    if ch == " ":
        return [0, 0, 0]
    while len(cols) > 1 and cols[-1] == 0:
        cols.pop()
    while len(cols) > 1 and cols[0] == 0:
        cols.pop(0)
    return cols


def text_width(text, scale=1):
    text = normalize(text).replace("\n", " ")
    if not text:
        return 0
    return sum((len(glyph(c)) + 1) * scale for c in text) - scale


class Canvas:
    def __init__(self):
        self.p = [[0] * 128 for _ in range(32)]

    def pixel(self, x, y, v=1):
        x, y = int(x), int(y)
        if 0 <= x < 128 and 0 <= y < 32:
            self.p[y][x] = v

    def line(self, x0, y0, x1, y1, v=1):
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        while True:
            self.pixel(x0, y0, v)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def text(self, x, y, text, scale=1, v=1):
        text = normalize(text).replace("\n", " ")
        for ch in text:
            cols = glyph(ch)
            for cx, bits in enumerate(cols):
                for cy in range(8):
                    if bits & (1 << cy):
                        for a in range(scale):
                            for b in range(scale):
                                self.pixel(x + cx * scale + a, y + cy * scale + b, v)
            x += (len(cols) + 1) * scale

    def center(self, y, text, scale=1, v=1):
        self.text(max(0, (128 - text_width(text, scale)) // 2), y, text, scale, v)

    def header(self, left, right=""):
        for y in range(9):
            for x in range(128):
                self.p[y][x] = 1
        self.text(1, 1, fit(left, 125 - (text_width(right) + 4 if right else 0)), v=0)
        if right:
            self.text(127 - text_width(right), 1, right, v=0)

    def bar(self, x, y, w, h, fraction):
        fraction = max(0.0, min(1.0, fraction))
        for i in range(w):
            self.pixel(x + i, y)
            self.pixel(x + i, y + h - 1)
        for j in range(h):
            self.pixel(x, y + j)
            self.pixel(x + w - 1, y + j)
        for i in range(1, 1 + int(round((w - 2) * fraction))):
            for j in range(1, h - 1):
                self.pixel(x + i, y + j)

    def packed(self, shift=(0, 0)):
        dx, dy = shift
        out = bytearray(512)
        for y in range(32):
            for x in range(128):
                if self.p[y][x]:
                    xx, yy = x + dx, y + dy
                    if 0 <= xx < 128 and 0 <= yy < 32:
                        out[(yy // 8) * 128 + xx] |= 1 << (yy % 8)
        return bytes(out)


def fit(text, width=126):
    text = normalize(text).replace("\n", " ")
    if text_width(text) <= width:
        return text
    while text and text_width(text + "..") > width:
        text = text[:-1]
    return text + ".."


def wrap(text, width=126):
    lines = []
    for paragraph in normalize(text).split("\n"):
        current = ""
        for word in paragraph.split():
            candidate = (current + " " + word) if current else word
            if text_width(candidate) <= width:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            while text_width(word) > width:
                n = 1
                while n < len(word) and text_width(word[:n + 1]) <= width:
                    n += 1
                lines.append(word[:n])
                word = word[n:]
            current = word
        if current:
            lines.append(current)
    return lines or [""]


def paginate(lines, count, elapsed, interval):
    pages = [lines[i:i + count] for i in range(0, len(lines), count)] or [[""]]
    return pages[int(max(0, elapsed) / interval) % len(pages)]


def duration(seconds):
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60
    if days:
        return f"{days}d {hours}h {mins}m"
    if hours:
        return f"{hours}h {mins}m"
    return f"{mins}m"


def rate(kb):
    if kb >= 1024:
        return f"{kb / 1024:.1f} MB/s"
    if kb >= 100:
        return f"{kb:.0f} KB/s"
    return f"{kb:.1f} KB/s"


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


class SSD1306:
    """The bus descriptor is opened before privileges are dropped."""

    def __init__(self):
        self.fd = None
        try:
            self.fd = os.open(I2C_DEVICE, os.O_RDWR)
        except OSError as exc:
            self.open_error = exc.strerror or type(exc).__name__

    def write(self, data):
        if os.write(self.fd, data) != len(data):
            raise OSError("Short I2C write")

    def commands(self, values):
        self.write(bytes([0x00]) + bytes(values))

    def show(self, frame, contrast, rotation):
        if self.fd is None:
            raise FileNotFoundError(errno.ENOENT, getattr(self, "open_error", "I2C device unavailable"))
        inverted = str(rotation) == "180"
        self.commands([
            0xAE,
            0x20, 0x00,
            0x40,
            0xA0 if inverted else 0xA1,
            0xA8, 0x1F,
            0xC0 if inverted else 0xC8,
            0xD3, 0x00,
            0xDA, 0x02,
            0xD5, 0x80,
            0xD9, 0xF1,
            0xDB, 0x30,
            0x81, contrast,
            0xA4, 0xA6,
            0x8D, 0x14,
        ])
        self.frame(frame)
        self.commands([0xAF])

    def frame(self, frame):
        self.commands([0x21, 0, 127, 0x22, 0, 3])
        for offset in range(0, 512, 128):
            self.write(bytes([0x40]) + frame[offset:offset + 128])

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            finally:
                self.fd = None


def _below_threshold(v, threshold):
    try:
        value = float(v)
    except (TypeError, ValueError):
        return False
    return math.isfinite(value) and value < threshold


def battery_alerts(snapshot, threshold=20):
    result = []
    for item in snapshot.get("batteries", []):
        if _below_threshold(item[1], threshold):
            value = float(item[1])
            name = re.sub(r"\s+Battery(?: level)?$", "", str(item[0]), flags=re.IGNORECASE)
            result.append(("Low battery", f"{name}: {value:g}%"))
    listed = snapshot.get("battery_list")
    if isinstance(listed, list):
        entries = listed
    elif listed is None:
        entries = []
    elif isinstance(listed, dict):
        entries = [f"{k}: {v}" for k, v in listed.items()]
    else:
        entries = [listed]
    for entry in entries:
        text = str(entry).strip()
        if text.lower() in ("", "none", "no", "0", "[]", "{}", "unknown", "unavailable", "ok", "false", "no low batteries"):
            continue
        # Avoid duplicating a device already reported by its battery sensor.
        low = text.lower()
        if any(
            name and (name in low or low in name)
            for item in snapshot.get("batteries", [])
            if _below_threshold(item[1], threshold)
            for name in [str(item[0]).lower()]
        ):
            continue
        result.append(("Low battery", text))
    return result


HA_TEMPLATE = """
{%- set ns = namespace(items=[]) -%}
{%- for s in states.sensor -%}
 {%- if s.attributes.device_class == 'battery' and s.state | is_number -%}
   {%- if s.state | float < __BATTERY_THRESHOLD__ -%}
     {%- set ns.items = ns.items + [[s.name, s.state | float]] -%}
   {%- endif -%}
 {%- elif s.attributes.battery_level is number -%}
   {%- if s.attributes.battery_level | float < __BATTERY_THRESHOLD__ -%}
     {%- set ns.items = ns.items + [[s.name, s.attributes.battery_level | float]] -%}
   {%- endif -%}
 {%- endif -%}
{%- endfor -%}
{%- for s in states | rejectattr('domain', 'eq', 'sensor') -%}
 {%- if s.attributes.battery_level is number -%}
   {%- if s.attributes.battery_level | float < __BATTERY_THRESHOLD__ -%}
     {%- set ns.items = ns.items + [[s.name, s.attributes.battery_level | float]] -%}
   {%- endif -%}
 {%- endif -%}
{%- endfor -%}

{{ {'batteries': ns.items,
    'battery_list': __BATTERY_LIST__,
    'timezone': now().tzname()} | to_json }}
""".replace("states | rejectattr('domain', 'eq', 'sensor')", "states")


def ha_template(opts):
    threshold = int(opts.get("battery_threshold", 20))
    entity = str(opts.get("battery_list_entity") or "").strip()
    listed = "None"
    if entity:
        if re.fullmatch(r"[a-z_][a-z0-9_]*\.[a-z0-9_]+", entity):
            listed = f"states('{entity}')"
        else:
            log.warning("Ignoring invalid battery_list_entity; expected a Home Assistant entity ID")
    return HA_TEMPLATE.replace("__BATTERY_THRESHOLD__", str(threshold)).replace("__BATTERY_LIST__", listed)


class Monitor:
    def __init__(self, token, opts, stop):
        self.token = token
        self.opts = opts
        self.stop = stop
        self.lock = threading.Lock()
        self.started = time.monotonic()
        self.data = {
            "ha": "checking",
            "version": "?",
            "ha_uptime": None,
            "ip": "",
            "interface": "",
            "addons": [],
            "batteries": [],
            "battery_list": None,
            "sd_errors": 0,
            "sd_new": 0,
            "sd_monotonic": None,
        }
        self.denied = set()
        self.failed_paths = set()
        self.ha_failures = 0
        self.ha_first_seen = None
        self.addon_down_since = {}

    def request(self, path, body=None, raw=False, headers=None):
        if path in self.denied:
            raise PermissionError("Access previously denied")
        h = {"Authorization": "Bearer " + self.token}
        if body is not None:
            h["Content-Type"] = "application/json"
        if headers:
            h.update(headers)
        req = urllib.request.Request(
            "http://supervisor" + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers=h,
        )
        try:
            with urllib.request.urlopen(req, timeout=4) as resp:
                content = resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                self.denied.add(path)
                log.error("Access to %s denied (HTTP %d); no further requests to this endpoint", path, exc.code)
            raise
        if raw:
            return content.decode("utf-8", "replace")
        return json.loads(content)

    def safe(self, key, fn):
        try:
            value = fn()
        except Exception as exc:
            if key not in self.failed_paths:
                if isinstance(exc, PermissionError):
                    log.debug("%s unavailable", key)
                else:
                    code = f"HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__
                    log.info("%s temporarily unavailable (%s)", key, code)
                self.failed_paths.add(key)
            return False, None
        if key in self.failed_paths:
            self.failed_paths.remove(key)
            log.info("%s is available again", key)
        return True, value

    def addon_status(self):
        data = self.request("/supervisor/info")["data"]
        result = []
        for app in data.get("addons", []):
            item = dict(app)
            if item.get("state") != "started":
                slug = item.get("slug", "")
                path = "/addons/" + urllib.parse.quote(slug, safe="") + "/info"
                info = self.request(path)["data"]
                item["boot"] = info.get("boot")
                item["state"] = info.get("state", item.get("state"))
            result.append(item)
        return {"apps": result}

    def poll_once(self):
        now = time.monotonic()
        updates = {}

        ok, cfg = self.safe("Home Assistant", lambda: self.request("/core/api/config"))
        if ok:
            self.ha_failures = 0
            state = str(cfg.get("state", "UNKNOWN"))
            updates["ha"] = state
            updates["version"] = cfg.get("version", "?")
            updates["timezone"] = cfg.get("time_zone")
            ok2, bat = self.safe(
                "Battery sensors",
                lambda: json.loads(self.request("/core/api/template", {"template": ha_template(self.opts)}, raw=True)),
            )
            if ok2:
                updates["batteries"] = bat.get("batteries", [])
                updates["battery_list"] = bat.get("battery_list")
        else:
            self.ha_failures += 1
            updates["ha"] = "unresponsive"
            self.ha_first_seen = None

        ok, core = self.safe("Core info", lambda: self.request("/core/info")["data"])
        if ok:
            updates["version"] = core.get("version") or updates.get("version") or "?"

        ok, net = self.safe("Network info", lambda: self.request("/network/info")["data"])
        if ok:
            candidates = []
            for iface in net.get("interfaces", []):
                # v1 response
                ipv4 = iface.get("ipv4") or {}
                addresses = ipv4.get("address") or ipv4.get("addresses") or []
                if not addresses and iface.get("state"):
                    addresses = (iface.get("state", {}).get("ipv4") or {}).get("addresses", [])
                if iface.get("connected", True):
                    for address in addresses:
                        candidates.append((not iface.get("primary", False), address.split("/")[0], iface.get("interface") or iface.get("name", "")))
            candidates.sort(key=lambda x: x[0])
            if candidates:
                updates["ip"], updates["interface"] = candidates[0][1], candidates[0][2]
            else:
                updates["ip"], updates["interface"] = "", ""

        ok, apps = self.safe("Add-on status", self.addon_status)
        if ok:
            down = []
            current = set()
            ignored = set(self.opts.get("ignored_addons") or [])
            for app in apps.get("apps", []):
                slug = app.get("slug", "")
                state = app.get("state")
                if state == "started":
                    continue
                problem = state == "error" or app.get("boot") == "auto" or self.opts.get("alert_manual_addons", False)
                if not problem or slug in ignored:
                    continue
                current.add(slug)
                since = self.addon_down_since.setdefault(slug, now)
                if now - since >= 30:
                    down.append({"name": app.get("name") or slug, "state": state or "unknown"})
            self.addon_down_since = {k: v for k, v in self.addon_down_since.items() if k in current}
            updates["addons"] = down

        with self.lock:
            self.data.update(updates)

    def run(self):
        while not self.stop.is_set():
            try:
                self.poll_once()
            except Exception:
                log.exception("Status monitor iteration failed")
            self.stop.wait(10)

    def snapshot(self):
        with self.lock:
            return dict(self.data)

    def alerts(self, now):
        d = self.snapshot()
        alerts = []
        try:
            uptime = float(read_text("/proc/uptime").split()[0])
        except (OSError, ValueError):
            uptime = now - self.started
        grace = now - self.started < 60 or uptime < 120
        if not grace and self.ha_failures >= 2:
            alerts.append(("ALERT: Home Assistant", "HA Core not responding"))
        if d.get("sd_new", 0) > 0:
            alerts.append(("ALERT: SD card", f"{d['sd_new']} new I/O errors ({d['sd_errors']} this boot)"))
        if not grace:
            for app in d.get("addons", []):
                alerts.append(("ALERT: Add-on", f"{app['name']}: {app['state']}"))
            alerts.extend(battery_alerts(d, int(self.opts.get("battery_threshold", 20))))
        return alerts


class Display:
    def __init__(self, opts, token, stop, sd_factory=None):
        self.opts = opts
        self.stop = stop
        self.lock = threading.RLock()
        self.ssd = SSD1306() if opts.get("display_enabled", True) else None
        self.monitor = Monitor(token, opts, stop)
        self.history = collections.deque(maxlen=64)
        self.cpu_prev = None
        self.message = ""
        self.message_at = 0.0
        self.message_until = None
        self.started = time.monotonic()
        self.threads = []
        self.sd = sd_factory(self) if sd_factory else None
        self.connected = False

    def set_message(self, payload):
        timeout = float(self.opts.get("message_timeout", 30))
        text = payload
        stripped = payload.strip()
        if stripped.startswith("{"):
            try:
                obj = json.loads(stripped)
            except ValueError:
                obj = None
            if isinstance(obj, dict) and "message" in obj:
                text = str(obj["message"])
                if "timeout" in obj:
                    timeout = float(obj["timeout"])
                    if not math.isfinite(timeout) or timeout < 0:
                        raise ValueError("Invalid message timeout")
        text = text[:255]
        with self.lock:
            self.message = text
            self.message_at = time.monotonic()
            self.message_until = self.message_at + timeout if text and timeout > 0 else None
            return self.message

    def expire_message(self):
        with self.lock:
            if self.message and self.message_until is not None and time.monotonic() >= self.message_until:
                self.message = ""
                self.message_until = None
                return True
        return False

    def record_disk(self, sectors, seconds, burst):
        kb = max(0, sectors) * 512 / 1024 / max(0.001, seconds)
        with self.lock:
            self.history.append((kb, bool(burst)))

    def local_time(self):
        tzname = self.monitor.snapshot().get("timezone")
        if tzname:
            try:
                from zoneinfo import ZoneInfo
                return datetime.datetime.now(ZoneInfo(tzname))
            except Exception:
                pass
        return datetime.datetime.now()

    def night(self, local=None):
        local = local or self.local_time()
        now = local.strftime("%H:%M")
        def valid(value, default):
            value = str(value)
            return value if re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value) else default
        start = valid(self.opts["night_start"], "22:00")
        end = valid(self.opts["night_end"], "07:00")
        if start == end:
            return False
        if start < end:
            return start <= now < end
        return now >= start or now < end

    def system(self):
        temp = None
        try:
            temp = float(read_text("/sys/class/thermal/thermal_zone0/temp")) / 1000
        except (OSError, ValueError):
            pass
        load = 0.0
        try:
            load = os.getloadavg()[0]
        except OSError:
            pass
        cpu = 0.0
        try:
            values = [int(v) for v in read_text("/proc/stat").splitlines()[0].split()[1:9]]
            total, idle = sum(values), values[3] + values[4]
            if self.cpu_prev:
                dt, di = total - self.cpu_prev[0], idle - self.cpu_prev[1]
                if dt == 0:
                    cpu = getattr(self, "cpu_last", 0.0)
                else:
                    cpu = 100.0 * (dt - di) / dt
                    self.cpu_prev = (total, idle)
            else:
                self.cpu_prev = (total, idle)
        except (OSError, ValueError, IndexError):
            pass
        self.cpu_last = cpu
        used = total_mem = 0.0
        try:
            mem = {}
            for line in read_text("/proc/meminfo").splitlines():
                k, v = line.split(":", 1)
                mem[k] = int(v.split()[0])
            total_mem = mem["MemTotal"] / 1048576
            used = (mem["MemTotal"] - mem.get("MemAvailable", mem.get("MemFree", 0))) / 1048576
        except (OSError, ValueError, KeyError):
            pass
        return temp, load, cpu, used, total_mem

    def render(self, now, force_page=None):
        c = Canvas()
        d = self.monitor.snapshot()
        interval = float(self.opts["page_interval"])
        slot = int((now - self.started) / interval)
        alerts = self.monitor.alerts(now)
        with self.lock:
            message = self.message
            message_at = self.message_at
            history = list(self.history)

        if force_page:
            page = force_page
        elif message:
            page = "message"
        elif alerts:
            page = "alert"
        else:
            pages = [p for p in self.opts.get("enabled_pages", []) if p in ("ha", "network", "system", "disk")]
            if not pages:
                return c, "off"
            page = pages[slot % len(pages)]

        # A serious HA failure remains visible even while a message is displayed.
        if not force_page and message and self.ha_down(alerts) and slot % 3 == 2:
            page = "alert"

        if page == "message":
            lines = wrap(message, 126)
            for i, line in enumerate(paginate(lines, 4, now - message_at, interval)):
                c.text(1, i * 8, line)
        elif page == "alert":
            index = slot % len(alerts) if alerts else 0
            title, detail = alerts[index] if alerts else ("Alerts", "No alerts")
            c.header(title, f"{index + 1}/{len(alerts)}" if len(alerts) > 1 else "")
            for i, line in enumerate(paginate(wrap(detail, 126), 2, now - self.started, interval * max(1, len(alerts)))):
                c.text(1, 12 + i * 11, line)
        elif page == "ha":
            state = d["ha"]
            label = {"RUNNING": "OK", "STARTING": "Starting", "NOT_RUNNING": "Starting",
                     "STOPPING": "Stopping", "unresponsive": "No response", "checking": "Checking"}.get(state, state.title())
            c.header("Home Assistant", label)
            c.text(1, 12, fit("Core " + str(d["version"])))
            try:
                up = float(read_text("/proc/uptime").split()[0])
            except (OSError, ValueError):
                up = 0
            c.text(1, 23, fit("Pi up " + duration(up)))
        elif page == "network":
            c.header("Network", d["interface"] or "")
            ip = d["ip"] or "No IP address"
            if text_width(ip, 2) <= 128:
                c.center(13, ip, 2)
            else:
                # Stretch the bitmap by 2 vertically only if a wider layout fits.
                tmp = Canvas()
                tmp.center(0, ip)
                for y in range(8):
                    for x in range(128):
                        if tmp.p[y][x]:
                            c.pixel(x, 13 + 2 * y)
                            c.pixel(x, 14 + 2 * y)
        elif page == "system":
            temp, load, cpu, used, total = self.system()
            c.header("Raspberry Pi", f"{temp:.1f}°C" if temp is not None else "--")
            c.text(1, 12, fit(f"CPU {cpu:.0f}%  Load {load:.2f}"))
            mem = f"RAM {used:.1f}/{total:.1f}G"
            c.text(1, 23, mem)
            x = text_width(mem) + 5
            if 127 - x >= 12 and total:
                c.bar(x, 23, 127 - x, 7, used / total)
        elif page == "disk":
            current = history[-1][0] if history else 0
            flashing = bool(history and history[-1][1])
            c.header("SD card", ("* " if flashing else "") + rate(current))
            top, bottom = 12, 31
            peak = max([h[0] for h in history] + [0])
            threshold = float(self.opts["burst_threshold_sectors"]) * 0.5 / float(self.opts["poll_interval"])
            scale = max(peak, threshold * 1.25, 1.0)
            # Logarithmic height keeps small writes visible beside large bursts.
            def height(v):
                return int(round((bottom - top) * math.log1p(max(0, v)) / math.log1p(scale)))
            ty = bottom - height(threshold)
            for x in range(0, 128, 4):
                c.pixel(x, ty)
            offset = 128 - 2 * len(history)
            previous = None
            for i, (value, burst) in enumerate(history):
                x = offset + i * 2
                y = bottom - height(value)
                if previous is not None:
                    c.line(previous[0], previous[1], x, y)
                c.pixel(x, y)
                c.pixel(x + 1, y)
                if burst:
                    c.line(x, top, x, bottom)
                previous = (x + 1, y)
            if not history:
                c.line(0, bottom, 127, bottom)
        return c, page

    @staticmethod
    def ha_down(alerts):
        return any(title == "ALERT: Home Assistant" for title, _ in alerts)

    def start(self):
        self.threads.append(threading.Thread(target=self.monitor.run, daemon=True, name="monitor"))
        if self.sd:
            self.threads.append(threading.Thread(target=self.sd.run, daemon=True, name="sd-monitor"))
        if self.ssd:
            self.threads.append(threading.Thread(target=self.run, daemon=True, name="oled"))
        for t in self.threads:
            t.start()

    def run(self):
        address = int(str(self.opts["display_address"]), 0)
        last = None
        last_contrast = None
        last_send = 0.0
        next_retry = 0.0
        announced_missing = False
        try:
            while not self.stop.is_set():
                now = time.monotonic()
                if now < next_retry:
                    self.stop.wait(0.2)
                    continue
                try:
                    saver = self.opts["screen_saver"]
                    night = self.night() and saver != "off"
                    contrast = int(self.opts["display_contrast"])
                    shift = (0, 0)
                    if night:
                        if saver in ("dim", "dim_and_shift"):
                            contrast = min(contrast, int(self.opts["night_contrast"]))
                        if saver in ("shift", "dim_and_shift"):
                            shift = [(0, 0), (1, 0), (-1, 0)][int((now - self.started) / 60) % 3]
                    canvas, page = self.render(now)
                    frame = canvas.packed(shift)
                    if not self.connected:
                        fcntl.ioctl(self.ssd.fd, I2C_SLAVE, address) if self.ssd.fd is not None else None
                        self.ssd.show(frame, contrast, self.opts["display_rotation"])
                        self.connected = True
                        announced_missing = False
                        last, last_contrast, last_send = frame, contrast, now
                        log.info("OLED connected at 0x%02X", address)
                    else:
                        if contrast != last_contrast:
                            self.ssd.commands([0x81, contrast])
                            last_contrast = contrast
                        # Reinitialize periodically so a power-cycled display recovers.
                        if now - last_send >= 30:
                            self.ssd.show(frame, contrast, self.opts["display_rotation"])
                            last_send = now
                            last = frame
                        elif frame != last:
                            self.ssd.frame(frame)
                            last = frame
                except OSError:
                    self.connected = False
                    if not announced_missing:
                        log.info("OLED not detected; retrying in the background every 10 seconds")
                        announced_missing = True
                    next_retry = time.monotonic() + 10
                    continue
                except Exception:
                    log.exception("OLED rendering failed; retrying")
                    next_retry = time.monotonic() + 10
                    continue
                self.stop.wait(0.25)
        finally:
            if self.connected:
                try:
                    self.ssd.frame(bytes(512))
                    self.ssd.commands([0xAE])
                except OSError:
                    pass
            if self.ssd:
                self.ssd.close()
            self.connected = False


SD_ERROR = re.compile(
    r"(?:I/O error.*(?:mmcblk0|mmc0))"
    r"|(?:(?:Buffer I/O error).*mmcblk0)"
    r"|(?:mmc0:.*(?:error|timed out|timeout))"
    r"|(?:EXT4-fs error.*mmcblk0)",
    re.IGNORECASE,
)


class SDMonitor:
    """Read kernel messages; open the descriptor before dropping privileges."""
    def __init__(self, display):
        self.display = display
        self.fd = None
        self.started_us = int(time.clock_gettime(time.CLOCK_MONOTONIC) * 1_000_000)
        try:
            self.fd = os.open("/dev/kmsg", os.O_RDONLY | os.O_NONBLOCK)
        except OSError as exc:
            log.warning("Cannot open kernel log for SD monitoring: %s", exc.strerror)

    def groups(self):
        return []

    def run(self):
        import select
        d = self.display
        if self.fd is None:
            return
        total = 0
        new = 0
        try:
            while not d.stop.is_set():
                changed = False
                ready, _, _ = select.select([self.fd], [], [], 1.0)
                if ready:
                    for _ in range(2000):
                        try:
                            raw = os.read(self.fd, 16384)
                        except BlockingIOError:
                            break
                        except OSError as exc:
                            if exc.errno == errno.EPIPE:
                                continue  # Older ring-buffer records were overwritten.
                            raise
                        if not raw:
                            break
                        line = raw.decode("utf-8", "replace")
                        header, sep, message = line.partition(";")
                        if not sep:
                            continue
                        message = message.split("\n", 1)[0]
                        if not SD_ERROR.search(message):
                            continue
                        fields = header.split(",")
                        try:
                            mono = int(fields[2])
                        except (ValueError, IndexError):
                            mono = 0
                        total += 1
                        changed = True
                        if mono >= self.started_us:
                            with d.monitor.lock:
                                if d.monitor.data.get("sd_last_new") is None:
                                    new = 0
                                new += 1
                                d.monitor.data["sd_last_new"] = time.monotonic()
                            log.warning("New SD card I/O error detected")
                with d.monitor.lock:
                    last = d.monitor.data.get("sd_last_new")
                    expired = last is not None and time.monotonic() - last >= float(d.opts.get("sd_alert_minutes", 30)) * 60
                    if changed or expired:
                        d.monitor.data["sd_errors"] = total
                        d.monitor.data["sd_new"] = 0 if expired else new
                        if expired:
                            d.monitor.data["sd_last_new"] = None
                            new = 0
        except OSError as exc:
            log.warning("SD error monitoring stopped: %s", exc.strerror)
        finally:
            os.close(self.fd)
            self.fd = None
