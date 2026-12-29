"""Global pointer for Wayland compositors with no cursor-position interface
(Umbriel and friends).

* Motion, buttons and wheel come from /dev/input through libinput (needs read
  access, i.e. the "input" group). Only devices with a left mouse button are
  opened.
* libinput is the library the compositor itself uses, so configured with the
  same acceleration profile and speed it produces the same pointer motion,
  from which the position is integrated.
* The integration is anchored by a "probe": a transparent layer-shell surface
  per monitor that accepts input just long enough to learn where the pointer
  is. It runs at start-up, when Umbriel moves focus (which may warp the pointer
  without any mouse motion) and, to correct drift, after the mouse rests.
"""
import ctypes as C
import ctypes.util
import glob
import json
import os
import socket
import struct
import subprocess
import time

# libinput.h
DEVICE_REMOVED, MOTION, BUTTON = 2, 400, 402
SCROLLS = (404, 405, 406)  # wheel, finger, continuous
FLAT, ADAPTIVE = 1, 2
BUTTONS = {0x110: 1, 0x112: 2, 0x111: 3}  # left, middle, right -> X11 numbers


def has_bit(capability_words, bit, word_bits=struct.calcsize("l") * 8):
    """Test a bit in a sysfs capabilities string (most significant word first)."""
    words = capability_words.split()[::-1]
    index = bit // word_bits
    return index < len(words) and bool(int(words[index], 16) >> (bit % word_bits) & 1)


class _Interface(C.Structure):
    OPEN = C.CFUNCTYPE(C.c_int, C.c_char_p, C.c_int, C.c_void_p)
    CLOSE = C.CFUNCTYPE(None, C.c_int, C.c_void_p)
    _fields_ = [("open_restricted", OPEN), ("close_restricted", CLOSE)]


def _open(path, flags, _data):
    try:
        return os.open(path, flags)
    except OSError as error:
        return -error.errno


class LibinputSource:
    """Pointer events from chosen devices. Anything else is dropped unread."""

    def __init__(self, settings):
        self.settings = settings
        lib = self.lib = C.CDLL(ctypes.util.find_library("input") or "libinput.so.10")
        P, I, D, U = C.c_void_p, C.c_int, C.c_double, C.c_uint32

        def declare(name, result, *arguments):
            function = getattr(lib, "libinput_" + name)
            function.restype, function.argtypes = result, list(arguments)

        declare("path_create_context", P, C.POINTER(_Interface), P)
        declare("path_add_device", P, P, C.c_char_p)
        declare("dispatch", I, P)
        declare("get_event", P, P)
        declare("unref", P, P)
        declare("event_get_type", I, P)
        declare("event_get_device", P, P)
        declare("event_get_pointer_event", P, P)
        declare("event_destroy", None, P)
        declare("event_pointer_get_dx", D, P)
        declare("event_pointer_get_dy", D, P)
        declare("event_pointer_get_button", U, P)
        declare("event_pointer_get_button_state", I, P)
        declare("event_pointer_has_axis", I, P, I)
        declare("event_pointer_get_scroll_value", D, P, I)
        declare("device_config_tap_get_finger_count", I, P)
        declare("device_config_accel_set_profile", I, P, I)
        declare("device_config_accel_set_speed", I, P, D)
        # The callbacks must outlive the context.
        self.interface = _Interface(_Interface.OPEN(_open),
                                    _Interface.CLOSE(lambda fd, _: os.close(fd)))
        self.context = lib.libinput_path_create_context(C.byref(self.interface), None)
        if not self.context:
            raise RuntimeError("libinput could not be initialised")

    def add(self, path):
        lib = self.lib
        device = lib.libinput_path_add_device(self.context, path.encode())
        if not device:
            return None
        kind = "touchpad" if lib.libinput_device_config_tap_get_finger_count(device) else "mouse"
        profile, speed = self.settings[kind]
        if profile is not None:
            lib.libinput_device_config_accel_set_profile(device, profile)
        lib.libinput_device_config_accel_set_speed(device, speed)
        return device

    def drain(self):
        lib, events = self.lib, []
        lib.libinput_dispatch(self.context)
        while True:
            event = lib.libinput_get_event(self.context)
            if not event:
                return events
            kind = lib.libinput_event_get_type(event)
            if kind == DEVICE_REMOVED:
                events.append(("removed", lib.libinput_event_get_device(event)))
            elif kind in (MOTION, BUTTON) or kind in SCROLLS:
                pointer = lib.libinput_event_get_pointer_event(event)
                if kind == MOTION:
                    events.append(("motion", lib.libinput_event_pointer_get_dx(pointer),
                                   lib.libinput_event_pointer_get_dy(pointer)))
                elif kind == BUTTON:
                    events.append(("button", lib.libinput_event_pointer_get_button(pointer),
                                   lib.libinput_event_pointer_get_button_state(pointer) == 1))
                else:
                    for axis in (0, 1):  # vertical, horizontal
                        if lib.libinput_event_pointer_has_axis(pointer, axis):
                            events.append(("scroll", axis,
                                           lib.libinput_event_pointer_get_scroll_value(pointer, axis)))
            lib.libinput_event_destroy(event)

    def close(self):
        if self.context:
            self.lib.libinput_unref(self.context)
            self.context = None


class Mouse:
    def __init__(self, pattern="/sys/class/input/event*", source=None, settings=None):
        self.pattern = pattern
        self.source = source or LibinputSource(settings or accel_settings(umbriel_setting))
        self.devices = {}
        self.held = set()
        self.reads = 0

    def scan(self):
        for entry in glob.glob(self.pattern):
            path = "/dev/input/" + os.path.basename(entry)
            if path in self.devices:
                continue
            try:
                with open(entry + "/device/capabilities/key") as f:
                    if not has_bit(f.read(), 0x110):  # BTN_LEFT
                        continue
            except OSError:
                continue
            device = self.source.add(path) if os.access(path, os.R_OK) else None
            if device:
                self.devices[path] = device

    def read(self):
        """Return (held_mask, new_clicks, wheel_steps, dx, dy)."""
        if self.reads % 120 == 0:  # about every two seconds: hotplug
            self.scan()
        self.reads += 1
        clicks, wheel, dx, dy = [], 0, 0, 0
        for event in self.source.drain():
            if event[0] == "motion":
                dx, dy = dx + event[1], dy + event[2]
            elif event[0] == "button" and event[1] in BUTTONS:
                if event[2]:
                    self.held.add(BUTTONS[event[1]])
                    clicks.append(BUTTONS[event[1]])
                else:
                    self.held.discard(BUTTONS[event[1]])
            elif event[0] == "scroll" and event[2]:
                step = 1 if event[2] > 0 else -1
                wheel += -step if event[1] == 0 else step  # up and right are positive
            elif event[0] == "removed":
                self.devices = {p: d for p, d in self.devices.items() if d != event[1]}
                self.held.clear()
        mask = 0
        for button in self.held:
            mask |= 0x100 << (button - 1)  # same layout as the X11 backend
        return mask, clicks, wheel, dx, dy

    def close(self):
        self.source.close()
        self.devices.clear()


def _inside(x, y, rect):
    rx, ry, w, h = rect
    return rx <= x < rx + w and ry <= y < ry + h


class Reckoner:
    def __init__(self):
        self.coords = None

    def sync(self, x, y):
        self.coords = (x, y)

    def move(self, dx, dy, rects):
        if self.coords is None or not (dx or dy) or not rects:
            return
        x, y = self.coords
        nx, ny = x + dx, y + dy
        if not any(_inside(nx, ny, r) for r in rects):
            rx, ry, w, h = next((r for r in rects if _inside(x, y, r)), rects[0])
            nx = min(max(nx, rx), rx + w - 1)
            ny = min(max(ny, ry), ry + h - 1)
        self.coords = (nx, ny)


def resync_due(synced, moved, idle, since):
    """moved: since the last sync; idle/since: seconds since motion/last probe."""
    if not synced:
        return since >= .5
    return moved and idle >= .6 and since >= 20


def focus_probe_due(pending, since_click, since_probe):
    """Hold back after a click so a double-click is never intercepted."""
    return pending and since_click >= .5 and since_probe >= .25


class FocusTracker:
    """Spot focus changes in `umbriel subscribe workspaces` output."""
    def __init__(self):
        self.buffer = b""
        self.focus = None

    def feed(self, data):
        *lines, self.buffer = (self.buffer + data).split(b"\n")
        changed = False
        for line in lines:
            try:
                focus = next((w["output"], w["id"], w["focused_window"])
                             for w in json.loads(line)["data"] if w["focused"])
            except (ValueError, KeyError, TypeError, StopIteration):
                continue
            changed = changed or (self.focus is not None and focus != self.focus)
            self.focus = focus
        return changed


class FocusWatch:
    def __init__(self):
        self.tracker = FocusTracker()
        try:
            self.process = subprocess.Popen(["umbriel", "subscribe", "workspaces"],
                                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            os.set_blocking(self.process.stdout.fileno(), False)
        except OSError:  # not Umbriel: rely on the other corrections
            self.process = None

    def changed(self):
        changed = False
        while self.process:
            try:
                data = os.read(self.process.stdout.fileno(), 65536)
            except BlockingIOError:
                break
            if not data:
                self.close()
                break
            changed = self.tracker.feed(data) or changed
        return changed

    def close(self):
        if self.process:
            self.process.terminate()
            self.process.wait(timeout=2)
            self.process.stdout.close()
            self.process = None


def _string(text):
    raw = text.encode() + b"\0"
    return struct.pack("=I", len(raw)) + raw + b"\0" * (-len(raw) % 4)


def request(obj, opcode, body=b""):
    """One Wayland request on the wire."""
    return struct.pack("=II", obj, (8 + len(body)) << 16 | opcode) + body


class Nudger:
    """A zero-distance virtual pointer motion. It does not move the cursor,
    but makes the compositor work out which surface is under it, so a newly
    mapped probe learns the position even while the mouse is still."""
    MANAGER = "zwlr_virtual_pointer_manager_v1"

    def __init__(self, path=None):
        if path is None:
            path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", ""),
                                os.environ.get("WAYLAND_DISPLAY", "wayland-0"))
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.sock.settimeout(2)
            self.sock.connect(path)
            # ids: 2 registry, 3 sync callback, 4 manager, 5 virtual pointer
            self.sock.sendall(request(1, 1, struct.pack("=I", 2)) +
                              request(1, 0, struct.pack("=I", 3)))
            name = self._find_manager()
            self.sock.sendall(
                request(2, 0, struct.pack("=I", name) + _string(self.MANAGER)
                        + struct.pack("=II", 1, 4)) +
                request(4, 0, struct.pack("=II", 0, 5)))  # no particular seat
            self.sock.setblocking(False)
        except BaseException:
            self.sock.close()
            raise

    def _find_manager(self):
        buffer, found = b"", None
        while True:
            data = self.sock.recv(65536)
            if not data:
                raise OSError("Wayland connection closed")
            buffer += data
            while len(buffer) >= 8:
                obj, word = struct.unpack_from("=II", buffer)
                size = word >> 16
                if size < 8 or len(buffer) < size:
                    break
                body, buffer = buffer[8:size], buffer[size:]
                if obj == 2 and word & 0xFFFF == 0:
                    name, length = struct.unpack_from("=II", body)
                    if body[8:8 + length - 1] == self.MANAGER.encode():
                        found = name
                elif obj == 3:
                    if found is None:
                        raise OSError("compositor has no virtual pointer support")
                    return found

    def nudge(self):
        try:
            while self.sock.recv(65536):  # discard registry chatter
                pass
        except OSError:
            pass
        try:
            when = int(time.monotonic() * 1000) & 0xFFFFFFFF
            self.sock.sendall(request(5, 0, struct.pack("=Iii", when, 0, 0)) + request(5, 4))
        except OSError:
            pass

    def close(self):
        self.sock.close()


def umbriel_setting(key, default):
    try:
        return subprocess.run(["umbriel", "config", "get", key], capture_output=True,
                              text=True, timeout=2, check=True).stdout.strip().strip('"')
    except (OSError, subprocess.SubprocessError):
        return default


def accel_settings(get):
    """{"mouse"|"touchpad": (libinput profile or None, speed)} from Umbriel."""
    settings = {}
    for kind in ("mouse", "touchpad"):
        profile = {"flat": FLAT, "adaptive": ADAPTIVE}.get(
            get(f"input.{kind}.accel_profile", ""))
        try:
            speed = float(get(f"input.{kind}.sensitivity", "0"))
        except ValueError:
            speed = 0.0
        settings[kind] = (profile, speed)
    return settings


class Probe:
    """One-shot pointer locator built from invisible layer-shell surfaces."""
    TIMEOUT_MS = 120
    NUDGE_MS = (15, 45, 80)  # once the surfaces have had time to map

    def __init__(self, found):
        import cairo
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import Gdk, GLib, Gtk, GtkLayerShell
        self.cairo, self.Gdk, self.GLib = cairo, Gdk, GLib
        self.Gtk, self.Shell = Gtk, GtkLayerShell
        self.found = found
        self.windows = []
        self.timer = 0
        self.nudges = []
        try:
            self.nudger = Nudger()
        except OSError:
            self.nudger = None

    def start(self):
        if self.windows:
            return
        Gtk, Gdk, Shell = self.Gtk, self.Gdk, self.Shell
        display = Gdk.Display.get_default()
        for index in range(display.get_n_monitors()):
            monitor = display.get_monitor(index)
            window = Gtk.Window()
            window.set_app_paintable(True)
            visual = window.get_screen().get_rgba_visual()
            if visual:
                window.set_visual(visual)
            Shell.init_for_window(window)
            Shell.set_namespace(window, "cat-cursor-probe")
            Shell.set_monitor(window, monitor)
            Shell.set_layer(window, Shell.Layer.OVERLAY)
            Shell.set_keyboard_mode(window, Shell.KeyboardMode.NONE)
            Shell.set_exclusive_zone(window, -1)
            for edge in (Shell.Edge.TOP, Shell.Edge.BOTTOM,
                         Shell.Edge.LEFT, Shell.Edge.RIGHT):
                Shell.set_anchor(window, edge, True)
            window.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK |
                              Gdk.EventMask.POINTER_MOTION_MASK)
            window.connect("draw", self._draw)
            window.connect("enter-notify-event", self._pointer, monitor)
            window.connect("motion-notify-event", self._pointer, monitor)
            window.show_all()
            self.windows.append(window)
        self.timer = self.GLib.timeout_add(self.TIMEOUT_MS, self._expire)
        if self.nudger:
            self.nudges = [self.GLib.timeout_add(ms, self._nudge) for ms in self.NUDGE_MS]

    def _nudge(self):
        self.nudger.nudge()
        self.nudges.pop(0)
        return False

    def _draw(self, widget, cr):
        cr.set_operator(self.cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        return True

    def _pointer(self, widget, event, monitor):
        if self.windows:
            g = monitor.get_geometry()
            self.stop()
            self.found(g.x + event.x, g.y + event.y)
        return True

    def _expire(self):
        self.timer = 0
        self.stop()
        return False

    def stop(self):
        if self.timer:
            self.GLib.source_remove(self.timer)
            self.timer = 0
        for source in self.nudges:
            self.GLib.source_remove(source)
        self.nudges = []
        windows, self.windows = self.windows, []
        for window in windows:
            window.destroy()


class EvdevPointer:
    opcode = None

    def __init__(self):
        from gi.repository import Gdk
        self.Gdk = Gdk
        self.mouse = Mouse()
        self.mouse.scan()
        if not self.mouse.devices:
            raise RuntimeError('No readable mouse in /dev/input. Add yourself to the '
                               '"input" group and log in again.')
        self.reckoner = Reckoner()
        self.probe = Probe(self._found)
        self.focus = FocusWatch()
        self.focus_pending = False
        self.last_click = -1e9
        self.moved = False
        self.last_motion = 0.0
        self.last_probe = -1e9

    def _found(self, x, y):
        self.reckoner.sync(x, y)
        self.moved = False

    def _rects(self):
        display = self.Gdk.Display.get_default()
        rects = []
        for i in range(display.get_n_monitors()):
            g = display.get_monitor(i).get_geometry()
            rects.append((g.x, g.y, g.width, g.height))
        return rects

    @property
    def ready(self):
        return self.reckoner.coords is not None

    def position(self):
        return (*(self.reckoner.coords or (0, 0)), 0)

    def read(self, enabled=True):
        held, clicks, wheel, dx, dy = self.mouse.read()
        now = time.monotonic()
        if dx or dy:
            self.reckoner.move(dx, dy, self._rects())
            self.moved, self.last_motion = True, now
        if clicks or held:
            self.last_click = now
        self.focus_pending = self.focus.changed() or self.focus_pending
        focus_due = focus_probe_due(self.focus_pending, now - self.last_click,
                                    now - self.last_probe)
        if enabled and not held and (focus_due or resync_due(
                self.ready, self.moved, now - self.last_motion, now - self.last_probe)):
            self.focus_pending = False
            self.last_probe = now
            self.probe.start()
        if not enabled:
            held, clicks, wheel = 0, [], 0
        return (*(self.reckoner.coords or (0, 0)), held, clicks, wheel)

    @property
    def status(self):
        if not self.ready:
            return "Wayland · Finding the pointer…"
        return "Wayland · Global movement, clicks and scrolling"

    def close(self):
        self.probe.stop()
        if self.probe.nudger:
            self.probe.nudger.close()
        self.focus.close()
        self.mouse.close()
