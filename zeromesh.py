#!/usr/bin/env python3
"""ZeroMesh - cliente Meshtastic para la pantalla de la M5Stack CardputerZero.

Dibuja directamente en /dev/fb0 (320x170, RGB565), lee el teclado TCA8418 por
evdev y habla con meshtasticd por TCP (localhost:4403).

Pestanas: Chats, Nodos, Estado.  TAB cambia de pestana, flechas (Fn+F/X/Z/C)
mueven, OK abre, ESC vuelve/sale.

Opciones:
  --host HOST     meshtasticd remoto (por defecto localhost)
  --keys          modo prueba de teclado (muestra los codigos)
  --png DIR       en vez del framebuffer, guarda cada pantalla como PNG
"""
import fcntl
import glob
import json
import math
import mmap
import os
import select
import struct
import sys
import threading
import time

from PIL import Image, ImageDraw, ImageFont

try:
    import numpy as np
except ImportError:  # pragma: no cover - fallback lento
    np = None

APP_NAME = "ZeroMesh"
VERSION = "0.4.0"

# ---------------------------------------------------------------- aspecto ---
W, H = 320, 170
HEADER_H = 18
FOOTER_H = 15

BG = (14, 17, 22)
PANEL = (27, 34, 48)
SEL = (34, 50, 74)
TEXT = (230, 232, 236)
DIM = (138, 147, 163)
ACCENT = (79, 195, 247)
GREEN = (102, 187, 106)
RED = (239, 83, 80)
YELLOW = (255, 202, 40)
NAME_COLORS = [(129, 212, 250), (165, 214, 167), (255, 204, 128),
               (206, 147, 216), (255, 171, 145), (128, 222, 234),
               (230, 238, 156), (244, 143, 177)]

FONT_DIR = "/usr/share/fonts/truetype/dejavu"


def load_font(name, size):
    for path in (os.path.join(FONT_DIR, name),
                 os.path.join(FONT_DIR, "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


F_BODY = load_font("DejaVuSans.ttf", 12)
F_BOLD = load_font("DejaVuSans-Bold.ttf", 12)
F_SMALL = load_font("DejaVuSans.ttf", 10)
F_TAB = load_font("DejaVuSans-Bold.ttf", 11)
F_BIG = load_font("DejaVuSans-Bold.ttf", 15)

# ---------------------------------------------------------------- teclado ---
KEY_ESC, KEY_BACKSPACE, KEY_TAB, KEY_ENTER = 1, 14, 15, 28
KEY_LEFTSHIFT, KEY_RIGHTSHIFT, KEY_CAPSLOCK = 42, 54, 58
KEY_LEFTCTRL, KEY_RIGHTCTRL = 29, 97
KEY_HOME, KEY_UP, KEY_PAGEUP, KEY_LEFT = 102, 103, 104, 105
KEY_RIGHT, KEY_END, KEY_DOWN, KEY_PAGEDOWN, KEY_DELETE = 106, 107, 108, 109, 111
KEY_SPACE, KEY_KPENTER, KEY_FN = 57, 96, 464
KEY_F, KEY_X, KEY_Z, KEY_C, KEY_Q = 33, 45, 44, 46, 16

LETTERS = {16: "q", 17: "w", 18: "e", 19: "r", 20: "t", 21: "y", 22: "u",
           23: "i", 24: "o", 25: "p", 30: "a", 31: "s", 32: "d", 33: "f",
           34: "g", 35: "h", 36: "j", 37: "k", 38: "l", 44: "z", 45: "x",
           46: "c", 47: "v", 48: "b", 49: "n", 50: "m"}
DIGITS = {2: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8",
          10: "9", 11: "0"}
SHIFT_DIGITS = dict(zip("1234567890", "!@#$%^&*()"))

# Tabla del driver TCA8418 de M5Stack (codigos propios de la capa sym).
DEFAULT_SYMMAP = {26: "!", 27: "@", 39: "#", 40: "$", 41: "%", 43: "^",
                  51: "&", 52: "*", 53: "(", 94: ")", 55: "~", 69: "`",
                  70: "_", 71: "-", 72: "+", 73: "=", 74: "[", 75: "]",
                  76: "{", 77: "}", 79: ";", 80: ":", 81: "'", 82: '"',
                  83: "<", 85: ">", 86: "\\", 89: "|", 90: ",", 91: ".",
                  92: "/", 93: "?"}
KEYSYM_CHARS = {
    "exclam": "!", "at": "@", "numbersign": "#", "dollar": "$",
    "percent": "%", "asciicircum": "^", "ampersand": "&", "asterisk": "*",
    "parenleft": "(", "parenright": ")", "asciitilde": "~", "grave": "`",
    "underscore": "_", "minus": "-", "plus": "+", "equal": "=",
    "bracketleft": "[", "bracketright": "]", "braceleft": "{",
    "braceright": "}", "semicolon": ";", "colon": ":", "apostrophe": "'",
    "quotedbl": '"', "less": "<", "greater": ">", "backslash": "\\",
    "bar": "|", "comma": ",", "period": ".", "slash": "/", "question": "?",
    "space": " ", "ntilde": "ñ", "Ntilde": "Ñ", "aacute": "á",
    "eacute": "é", "iacute": "í", "oacute": "ó", "uacute": "ú",
}
KEYMAP_PATH = "/usr/share/keymaps/tca8418_keypad_m5stack_keymap.map"

EV_FORMAT = "llHHi"
EV_SIZE = struct.calcsize(EV_FORMAT)
EV_KEY, EV_REL = 0x01, 0x02
EVIOCGBIT_0 = 0x80004520


def load_symmap():
    """Lee el mapa del driver si existe; si no, usa la tabla por defecto."""
    table = {}
    try:
        with open(KEYMAP_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                parts = line.replace("=", " ").split()
                if len(parts) == 3 and parts[0] == "keycode":
                    ch = KEYSYM_CHARS.get(parts[2])
                    if ch is None and len(parts[2]) == 1:
                        ch = parts[2]
                    if ch:
                        table[int(parts[1])] = ch
    except (OSError, ValueError):
        pass
    return table or dict(DEFAULT_SYMMAP)


class Key:
    """Pulsacion ya traducida: nav (up/down/left/right/enter/esc/tab/back/
    del/pgup/pgdn/quit) o char (texto)."""

    __slots__ = ("nav", "char", "code")

    def __init__(self, nav=None, char=None, code=0):
        self.nav, self.char, self.code = nav, char, code

    def __repr__(self):
        return f"Key(nav={self.nav!r}, char={self.char!r}, code={self.code})"


class Keyboard:
    def __init__(self):
        self.symmap = load_symmap()
        self.shift = self.fn = self.ctrl = self.caps = False
        self.fn_used = self.fn_latched = False
        self.fds = self._open()

    @staticmethod
    def _supports(fd, ev_type):
        try:
            buf = bytearray(4)
            fcntl.ioctl(fd, EVIOCGBIT_0 | (len(buf) << 16), buf)
        except OSError:
            return False
        return bool(int.from_bytes(buf, "little") & (1 << ev_type))

    def _open(self):
        fds, seen = [], set()
        cands = [os.environ.get("INPUT_DEV", ""),
                 "/dev/input/by-path/platform-3f804000.i2c-event"]
        cands += sorted(glob.glob("/dev/input/event*"))
        for path in cands:
            if not path:
                continue
            real = os.path.realpath(path)
            if real in seen:
                continue
            seen.add(real)
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            if not self._supports(fd, EV_KEY) or self._supports(fd, EV_REL):
                os.close(fd)
                continue
            fds.append(fd)
        return fds

    def read(self, fd):
        """Lee eventos crudos de un fd y devuelve [(code, value)]."""
        out = []
        try:
            data = os.read(fd, EV_SIZE * 64)
        except OSError:
            return out
        for off in range(0, len(data) - EV_SIZE + 1, EV_SIZE):
            _s, _u, etype, code, value = struct.unpack(
                EV_FORMAT, data[off:off + EV_SIZE])
            if etype == EV_KEY:
                out.append((code, value))
        return out

    def translate(self, code, value):
        """value: 1 pulsada, 2 repeticion, 0 soltada.  Devuelve Key o None."""
        down = value != 0
        if code in (KEY_LEFTSHIFT, KEY_RIGHTSHIFT):
            self.shift = down
            return None
        if code == KEY_FN:
            if value == 1:
                self.fn, self.fn_used = True, False
            elif value == 0:
                # Fn pulsada y soltada sola: vale para la siguiente tecla
                self.fn_latched = not self.fn_used
                self.fn = False
            return None
        if code in (KEY_LEFTCTRL, KEY_RIGHTCTRL):
            self.ctrl = down
            return None
        if not down:
            return None
        if code == KEY_CAPSLOCK:
            if value == 1:
                self.caps = not self.caps
            return None
        fn = getattr(self, "fn", False) or getattr(self, "fn_latched", False)
        if fn:
            self.fn_used = True
            self.fn_latched = False
            nav = {KEY_F: "up", KEY_X: "down", KEY_Z: "left",
                   KEY_C: "right"}.get(code)
            if nav:
                return Key(nav=nav, code=code)
        if self.ctrl and code == KEY_Q:
            return Key(nav="quit", code=code)
        nav = {KEY_UP: "up", KEY_DOWN: "down", KEY_LEFT: "left",
               KEY_RIGHT: "right", KEY_ENTER: "enter", KEY_KPENTER: "enter",
               KEY_ESC: "esc", KEY_TAB: "tab", KEY_BACKSPACE: "back",
               KEY_DELETE: "back", KEY_PAGEUP: "pgup",
               KEY_PAGEDOWN: "pgdn", KEY_HOME: "esc"}.get(code)
        if nav:
            return Key(nav=nav, code=code)
        if code in self.symmap:
            return Key(char=self.symmap[code], code=code)
        if code in LETTERS:
            ch = LETTERS[code]
            if self.shift != self.caps:
                ch = ch.upper()
            return Key(char=ch, code=code)
        if code in DIGITS:
            ch = DIGITS[code]
            return Key(char=SHIFT_DIGITS[ch] if self.shift else ch, code=code)
        if code == KEY_SPACE:
            return Key(char=" ", code=code)
        return Key(code=code)  # tecla desconocida (util en --keys)


# --------------------------------------------------------------- pantalla ---
def to_rgb565(img):
    if np is not None:
        a = np.asarray(img, dtype=np.uint16)
        v = ((a[:, :, 0] & 0xF8) << 8) | ((a[:, :, 1] & 0xFC) << 3) | \
            (a[:, :, 2] >> 3)
        return v.astype("<u2").tobytes()
    px = img.load()
    buf = bytearray(img.width * img.height * 2)
    i = 0
    for y in range(img.height):
        for x in range(img.width):
            r, g, b = px[x, y][:3]
            v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
            buf[i] = v & 0xFF
            buf[i + 1] = v >> 8
            i += 2
    return bytes(buf)


def _sysfs(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


class FramebufferDisplay:
    FBIOGET_VSCREENINFO = 0x4600

    def __init__(self, dev="/dev/fb0"):
        global W, H
        self.fd = os.open(dev, os.O_RDWR)
        self.bpp, self.yoff, vyres = 16, 0, None
        try:
            buf = bytearray(160)
            fcntl.ioctl(self.fd, self.FBIOGET_VSCREENINFO, buf)
            xres, yres, _xv, vyres, _xo, yoff, bpp = struct.unpack_from(
                "7I", buf)
            if xres >= 160 and yres >= 80:
                W, H = xres, yres
            self.bpp, self.yoff = bpp or 16, yoff
        except OSError:
            pass
        self.px = 4 if self.bpp == 32 else 2
        self.stride = int(_sysfs("/sys/class/graphics/fb0/stride",
                                 W * self.px) or W * self.px)
        rows = max(H + self.yoff, vyres or 0, H)
        self.mm = mmap.mmap(self.fd, self.stride * rows, mmap.MAP_SHARED,
                            mmap.PROT_WRITE | mmap.PROT_READ)

    def _encode(self, img):
        if self.px == 4:
            return img.convert("RGBX").tobytes("raw", "BGRX")
        return to_rgb565(img)

    def show(self, img):
        data = self._encode(img)
        row = W * self.px
        base = self.yoff * self.stride
        if self.stride == row:
            self.mm.seek(base)
            self.mm.write(data)
        else:
            for y in range(H):
                self.mm.seek(base + y * self.stride)
                self.mm.write(data[y * row:(y + 1) * row])

    def close(self):
        try:
            self.show(Image.new("RGB", (W, H), (0, 0, 0)))
            self.mm.close()
            os.close(self.fd)
        except (OSError, ValueError):
            pass


class Backlight:
    """Apaga/enciende la pantalla: /sys/class/backlight o FBIOBLANK."""

    FBIOBLANK = 0x4611

    def __init__(self, fb_fd=None):
        self.fb_fd = fb_fd
        self.dirs = sorted(glob.glob("/sys/class/backlight/*"))
        self.saved = {}
        self.is_off = False

    def _write(self, path, value):
        try:
            with open(path, "w") as f:
                f.write(str(value))
            return True
        except OSError:
            return False

    def _blank(self, mode):
        if self.fb_fd is None:
            return False
        try:
            fcntl.ioctl(self.fb_fd, self.FBIOBLANK, mode)
            return True
        except OSError:
            return False

    def off(self):
        if self.is_off:
            return
        done = False
        for d in self.dirs:
            cur = _sysfs(os.path.join(d, "brightness"))
            if cur is not None:
                self.saved[d] = cur
            if self._write(os.path.join(d, "bl_power"), 4) or \
                    self._write(os.path.join(d, "brightness"), 0):
                done = True
        if self._blank(4):  # FB_BLANK_POWERDOWN
            done = True
        self.is_off = True
        return done

    def on(self):
        if not self.is_off:
            return
        for d in self.dirs:
            self._write(os.path.join(d, "bl_power"), 0)
            prev = self.saved.get(d)
            if prev and prev != "0":
                self._write(os.path.join(d, "brightness"), prev)
            else:
                mx = _sysfs(os.path.join(d, "max_brightness"))
                if mx:
                    self._write(os.path.join(d, "brightness"), mx)
        self._blank(0)  # FB_BLANK_UNBLANK
        self.is_off = False


class PngDisplay:
    def __init__(self, folder):
        self.folder = folder
        self.n = 0
        os.makedirs(folder, exist_ok=True)

    def show(self, img):
        self.n += 1
        img.save(os.path.join(self.folder, f"frame_{self.n:03d}.png"))

    def close(self):
        pass


# ------------------------------------------------------------------ datos ---
HIST_DIR = os.path.join(os.path.expanduser("~"), ".local", "share",
                        "zeromesh")
_OLD_DIR = os.path.join(os.path.expanduser("~"), ".local", "share", "meshzero")
if not os.path.exists(HIST_DIR) and os.path.isdir(_OLD_DIR):
    try:  # conservar el historial de cuando la app se llamaba MeshZero
        os.rename(_OLD_DIR, HIST_DIR)
    except OSError:
        pass
HIST_FILE = os.path.join(HIST_DIR, "history.json")
MAX_PER_CONV = 200
MAX_TEXT_BYTES = 200


def now():
    return time.time()


def ago(ts):
    if not ts:
        return "?"
    d = max(0, int(now() - ts))
    if d < 60:
        return "ahora"
    if d < 3600:
        return f"{d // 60}m"
    if d < 86400:
        return f"{d // 3600}h"
    return f"{d // 86400}d"


def haversine_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * \
        math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(min(1.0, h)))


def node_pos(node):
    p = (node or {}).get("position") or {}
    lat, lon = p.get("latitude"), p.get("longitude")
    if lat is None and "latitudeI" in p:
        lat, lon = p["latitudeI"] / 1e7, p.get("longitudeI", 0) / 1e7
    if lat is None or lon is None or (lat == 0 and lon == 0):
        return None
    return (lat, lon)


def battery():
    for d in glob.glob("/sys/class/power_supply/*"):
        if _sysfs(os.path.join(d, "type")) != "Battery":
            continue
        cap = _sysfs(os.path.join(d, "capacity"))
        st = _sysfs(os.path.join(d, "status"), "")
        if cap is not None:
            try:
                return int(cap), st
            except ValueError:
                pass
    return None, ""


SETTINGS_FILE = os.path.join(HIST_DIR, "settings.json")
DEFAULT_QUICK = ["OK", "Recibido", "Voy en camino", "Ya llegué",
                 "Llámame cuando puedas", "Todo bien", "Espera un momento",
                 "¿Dónde estás?"]


class Settings:
    def __init__(self):
        self.sound = True
        self.timeout = 60          # segundos sin teclas; 0 = nunca
        self.quick = list(DEFAULT_QUICK)
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                data = json.load(f)
            self.sound = bool(data.get("sound", True))
            self.timeout = int(data.get("timeout", 60))
            q = [str(x) for x in data.get("quick", []) if str(x).strip()]
            if q:
                self.quick = q[:9]
        except (OSError, ValueError):
            pass

    def save(self):
        try:
            os.makedirs(HIST_DIR, exist_ok=True)
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump({"sound": self.sound, "timeout": self.timeout,
                           "quick": self.quick}, f,
                          ensure_ascii=False, indent=1)
        except OSError:
            pass


class Beeper:
    """Pitido corto por el altavoz (aplay).  Silencioso si no hay audio."""

    def __init__(self):
        import shutil
        self.aplay = shutil.which("aplay")
        self.path = os.path.join("/tmp", f"zeromesh_beep_{os.getuid()}.wav")
        self.last = 0.0
        self.good = None
        if not os.path.exists(self.path):
            self._make_wav()

    def _make_wav(self):
        import wave
        rate, frames = 22050, bytearray()
        # Silencio inicial: el amplificador de la Zero tarda en despertar
        # y se comeria un pitido corto.  Silencio final para no cortarlo.
        for freq, dur in ((0, 0.6), (880, 0.12), (0, 0.04), (1320, 0.16),
                          (0, 0.3)):
            n = int(rate * dur)
            for i in range(n):
                env = min(1.0, i / 200, (n - i) / 200)
                v = int(9000 * env * math.sin(2 * math.pi * freq * i / rate)) \
                    if freq else 0
                frames += struct.pack("<h", v)
        try:
            with wave.open(self.path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(bytes(frames))
        except OSError:
            self.aplay = None

    @staticmethod
    def _pw_env():
        """Entorno para hablar con PipeWire (el sistema de audio del
        lanzador), tambien si la app corre como root."""
        env = dict(os.environ)
        rt = env.get("XDG_RUNTIME_DIR")
        if not rt or not os.path.exists(os.path.join(rt, "pipewire-0")):
            for cand in sorted(glob.glob("/run/user/*/pipewire-0")):
                env["XDG_RUNTIME_DIR"] = os.path.dirname(cand)
                break
        return env

    def _players(self):
        """[(comando, entorno)] por orden de preferencia.  Primero PipeWire,
        que es por donde suena el lanzador; ALSA directo como reserva."""
        import shutil
        env = self._pw_env()
        cands = []
        for exe in ("pw-play", "paplay"):
            path = shutil.which(exe)
            if path:
                cands.append(([path], env))
        if self.aplay:
            cands += [([self.aplay, "-q", "-D", "pipewire"], env),
                      ([self.aplay, "-q", "-D",
                        "plughw:CARD=ES8389Audio,DEV=0"], None),
                      ([self.aplay, "-q"], None)]
        return cands

    def _play(self):
        import subprocess
        order = ([self.good] if self.good else []) + \
            [c for c in self._players() if c != self.good]
        for cmd, env in order:
            try:
                r = subprocess.run(cmd + [self.path], timeout=5, env=env,
                                   stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError):
                continue
            if r.returncode == 0:
                self.good = (cmd, env)
                return

    def beep(self):
        if time.time() - self.last < 2:
            return
        self.last = time.time()
        threading.Thread(target=self._play, daemon=True).start()


class Store:
    """Conversaciones y mensajes; compartido entre hilos."""

    def __init__(self, wake):
        self.lock = threading.RLock()
        self.convs = {}      # key -> {"msgs": [...], "unread": int, "last": ts}
        self.pending = {}    # packet id -> (key, msg)
        self.toast = None    # (texto, hasta)
        self._wake = wake
        self._dirty_hist = False
        self.load()

    @staticmethod
    def key_str(key):
        return f"{key[0]}:{key[1]}"

    def load(self):
        try:
            with open(HIST_FILE, encoding="utf-8") as f:
                data = json.load(f)
            for k, conv in data.items():
                kind, ident = k.split(":", 1)
                key = (kind, int(ident) if kind == "ch" else ident)
                for m in conv.get("msgs", []):
                    if m.get("status") == "sending":
                        m["status"] = "unknown"
                self.convs[key] = {"msgs": conv.get("msgs", [])[-MAX_PER_CONV:],
                                   "unread": conv.get("unread", 0),
                                   "last": conv.get("last", 0)}
        except (OSError, ValueError):
            pass

    def save(self):
        with self.lock:
            if not self._dirty_hist:
                return
            data = {self.key_str(k): v for k, v in self.convs.items()}
            self._dirty_hist = False
        try:
            os.makedirs(HIST_DIR, exist_ok=True)
            tmp = HIST_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, HIST_FILE)
        except OSError:
            pass

    def conv(self, key):
        with self.lock:
            return self.convs.setdefault(key, {"msgs": [], "unread": 0,
                                               "last": 0})

    def add(self, key, msg, unread=False):
        with self.lock:
            c = self.conv(key)
            c["msgs"].append(msg)
            del c["msgs"][:-MAX_PER_CONV]
            c["last"] = msg["t"]
            if unread:
                c["unread"] += 1
            self._dirty_hist = True
        self._wake()

    def set_status(self, pid, status, final):
        with self.lock:
            info = self.pending.get(pid)
            if not info:
                return
            info[1]["status"] = status
            if final:
                self.pending.pop(pid, None)
            self._dirty_hist = True
        self._wake()

    def read_all(self, key):
        with self.lock:
            c = self.conv(key)
            if c["unread"]:
                c["unread"] = 0
                self._dirty_hist = True

    def set_toast(self, text):
        with self.lock:
            self.toast = (text, now() + 4)
        self._wake()


class Mesh:
    """Conexion con meshtasticd y traduccion de paquetes a la Store."""

    def __init__(self, store, host, wake, iface_factory=None):
        self.store, self.host, self._wake = store, host, wake
        self.iface = None
        self.status = "conectando..."
        self.error = ""
        self.active_key = None
        self._factory = iface_factory
        self.on_message = None
        self.heard = {}           # node id -> hora local del ultimo paquete
        self._stop = False
        self._lock = threading.Lock()
        self._pub = None

    # -- conexion --
    def start(self):
        threading.Thread(target=self._connect_loop, daemon=True).start()

    def _connect_loop(self):
        try:
            from pubsub import pub
            self._pub = pub
            pub.subscribe(self._on_text, "meshtastic.receive.text")
            pub.subscribe(self._on_any, "meshtastic.receive")
            pub.subscribe(self._on_lost, "meshtastic.connection.lost")
            pub.subscribe(self._on_node, "meshtastic.node.updated")
        except ImportError as e:
            self.status, self.error = "falta libreria", str(e)
            self._wake()
            return
        while not self._stop:
            if self.iface is None:
                try:
                    if self._factory:
                        iface = self._factory()
                    else:
                        import meshtastic.tcp_interface as tcp
                        iface = tcp.TCPInterface(hostname=self.host)
                    with self._lock:
                        self.iface = iface
                    self.status, self.error = "conectado", ""
                except Exception as e:  # noqa: BLE001
                    self.status = "sin conexion"
                    self.error = str(e)[:120]
                self._wake()
            time.sleep(5)

    def _on_lost(self, interface):
        with self._lock:
            if interface is self.iface:
                self.iface = None
        self.status = "reconectando..."
        self._wake()

    def _on_node(self, node, interface):
        self._wake()

    def close(self):
        self._stop = True
        with self._lock:
            iface, self.iface = self.iface, None
        if iface:
            try:
                iface.close()
            except Exception:  # noqa: BLE001
                pass

    # -- informacion --
    def my_id(self):
        info = self.my_node()
        return (info or {}).get("user", {}).get("id")

    def my_node(self):
        iface = self.iface
        if not iface:
            return None
        try:
            return iface.getMyNodeInfo()
        except Exception:  # noqa: BLE001
            return None

    def nodes(self):
        iface = self.iface
        if not iface or not iface.nodes:
            return {}
        return dict(iface.nodes)

    def name(self, node_id, long=False):
        node = self.nodes().get(node_id)
        u = (node or {}).get("user", {})
        if long:
            return u.get("longName") or u.get("shortName") or node_id or "?"
        return u.get("shortName") or u.get("longName") or node_id or "?"

    def channels(self):
        """[(indice, nombre)] de los canales activos."""
        iface = self.iface
        out = []
        try:
            chans = iface.localNode.channels or []
        except Exception:  # noqa: BLE001
            chans = []
        for ch in chans:
            try:
                if int(ch.role) == 0:
                    continue
                name = ch.settings.name or ""
                if not name and int(ch.role) == 1:
                    name = self.preset_name()
                out.append((int(ch.index), name or f"Canal {ch.index}"))
            except Exception:  # noqa: BLE001
                continue
        if not out:
            out = [(0, self.preset_name() or "Canal 0")]
        return out

    def _lora(self):
        try:
            return self.iface.localNode.localConfig.lora
        except Exception:  # noqa: BLE001
            return None

    def _enum_name(self, field, value):
        try:
            return self._lora().DESCRIPTOR.fields_by_name[field] \
                .enum_type.values_by_number[int(value)].name
        except Exception:  # noqa: BLE001
            return None

    def preset_name(self):
        lora = self._lora()
        if lora is None:
            return "LongFast"
        raw = self._enum_name("modem_preset", lora.modem_preset) or "LONG_FAST"
        return "".join(p.capitalize() for p in raw.split("_"))

    def region(self):
        lora = self._lora()
        if lora is None:
            return "?"
        return self._enum_name("region", lora.region) or str(lora.region)

    # -- paquetes --
    def _on_text(self, packet, interface):
        text = packet.get("decoded", {}).get("text", "")
        frm = packet.get("fromId")
        if not text or frm is None or frm == self.my_id():
            return
        to = packet.get("toId")
        if to and to != "^all" and to == self.my_id():
            key = ("dm", frm)
            label = f"DM {self.name(frm)}"
        else:
            key = ("ch", int(packet.get("channel", 0)))
            label = self.name(frm)
        msg = {"t": now(), "from": frm, "text": text, "mine": False,
               "snr": packet.get("rxSnr")}
        unread = key != self.active_key
        self.store.add(key, msg, unread=unread)
        if unread:
            self.store.set_toast(f"{label}: {text}")
        if self.on_message:
            self.on_message()

    # -- ajustes del nodo --
    def set_owner(self, long_name, short_name):
        """Cambia el nombre del nodo.  Devuelve texto de error o ''."""
        iface = self.iface
        if not iface:
            return "Sin conexión con meshtasticd"
        try:
            iface.localNode.setOwner(long_name=long_name,
                                     short_name=short_name)
        except SystemExit as e:  # la libreria usa our_exit()
            return str(e) or "Nombre no válido"
        except Exception as e:  # noqa: BLE001
            return str(e)[:80]
        me = self.my_node()
        if me is not None:
            me.setdefault("user", {}).update(longName=long_name,
                                             shortName=short_name)
        self._wake()
        return ""

    def private_channel(self):
        """(indice, nombre) del primer canal secundario, o None."""
        iface = self.iface
        try:
            for ch in iface.localNode.channels or []:
                if int(ch.role) == 2:
                    return int(ch.index), ch.settings.name or \
                        f"Canal {ch.index}"
        except Exception:  # noqa: BLE001
            pass
        return None

    def create_private(self, name="Privado"):
        """Crea un canal secundario con clave aleatoria.  (indice, error)."""
        iface = self.iface
        if not iface:
            return None, "Sin conexión con meshtasticd"
        try:
            node = iface.localNode
            free = None
            for ch in node.channels or []:
                if int(ch.index) > 0 and int(ch.role) == 0:
                    free = ch
                    break
            if free is None:
                return None, "No quedan huecos de canal libres"
            free.role = 2  # SECONDARY
            free.settings.name = name[:11]
            free.settings.psk = os.urandom(32)
            node.writeChannel(int(free.index))
            self._wake()
            return int(free.index), ""
        except SystemExit as e:
            return None, str(e) or "No se pudo crear el canal"
        except Exception as e:  # noqa: BLE001
            return None, str(e)[:80]

    def channel_url(self, index):
        """URL para AÑADIR solo ese canal desde la app del móvil."""
        import base64
        try:
            from meshtastic.protobuf import apponly_pb2
        except ImportError:
            from meshtastic import apponly_pb2  # versiones antiguas
        node = self.iface.localNode
        cs = apponly_pb2.ChannelSet()
        cs.settings.append(node.channels[index].settings)
        cs.lora_config.CopyFrom(node.localConfig.lora)
        s = base64.urlsafe_b64encode(cs.SerializeToString()).decode("ascii")
        return "https://meshtastic.org/e/?add=true#" + s.rstrip("=")

    def last_heard(self, node):
        """Ultima vez que oimos al nodo: lo que diga meshtasticd o, si es
        mas reciente, lo que hemos visto llegar nosotros."""
        nid = (node.get("user") or {}).get("id")
        return max(node.get("lastHeard") or 0, self.heard.get(nid, 0)) or None

    def _on_any(self, packet, interface):
        frm = packet.get("fromId")
        if frm and frm != self.my_id():
            self.heard[frm] = now()
        d = packet.get("decoded", {})
        if d.get("portnum") != "ROUTING_APP":
            return
        rid = d.get("requestId")
        with self.store.lock:
            info = self.store.pending.get(rid)
        if not info:
            return
        key, _msg = info
        err = (d.get("routing") or {}).get("errorReason", "NONE")
        if err != "NONE":
            self.store.set_status(rid, "failed", True)
        elif key[0] == "dm" and packet.get("fromId") == key[1]:
            self.store.set_status(rid, "delivered", True)
        else:
            self.store.set_status(rid, "mesh", key[0] != "dm")

    def send(self, key, text):
        msg = {"t": now(), "from": "me", "text": text, "mine": True,
               "status": "sending"}
        self.store.add(key, msg)
        iface = self.iface
        if not iface:
            msg["status"] = "failed"
            return
        try:
            if key[0] == "dm":
                pkt = iface.sendText(text, destinationId=key[1], wantAck=True)
            else:
                pkt = iface.sendText(text, wantAck=True, channelIndex=key[1])
            pid = getattr(pkt, "id", None)
            if pid is not None:
                with self.store.lock:
                    self.store.pending[pid] = (key, msg)
        except Exception:  # noqa: BLE001
            msg["status"] = "failed"
        self._wake()


# --------------------------------------------------------------- dibujo -----
def text_w(font, s):
    return font.getlength(s)


def ellipsize(font, s, width):
    if text_w(font, s) <= width:
        return s
    while s and text_w(font, s + "…") > width:
        s = s[:-1]
    return s + "…"


def wrap_px(font, s, width):
    out = []
    for para in s.split("\n"):
        words, line = para.split(" "), ""
        for w in words:
            cand = (line + " " + w) if line else w
            if text_w(font, cand) <= width:
                line = cand
                continue
            if line:
                out.append(line)
            while text_w(font, w) > width:  # palabra mas larga que la linea
                cut = len(w)
                while cut > 1 and text_w(font, w[:cut]) > width:
                    cut -= 1
                out.append(w[:cut])
                w = w[cut:]
            line = w
        out.append(line)
    return out


def name_color(ident):
    return NAME_COLORS[sum(map(ord, str(ident))) % len(NAME_COLORS)]


STATUS_MARK = {"sending": ("…", DIM), "mesh": ("✓", DIM),
               "delivered": ("✓✓", GREEN), "failed": ("✗", RED),
               "unknown": ("?", DIM)}

TABS = ["Chats", "Nodos", "Estado"]
TIMEOUTS = [30, 60, 120, 300, 0]


class App:
    def __init__(self, display, keyboard, mesh, store, settings=None):
        self.display, self.kb, self.mesh, self.store = (display, keyboard,
                                                        mesh, store)
        self.settings = settings or Settings()
        self.modal = None         # ventana emergente activa (dict) o None
        self.beeper = None
        self.tab = 0
        self.sel = [0, 0, 0]
        self.view = "tabs"        # "tabs" | "conv"
        self.conv_key = None
        self.draft = ""
        self.scroll = 0           # pixeles desplazados hacia arriba
        self.running = True
        self.keytest = []

    # ---------------- listas ----------------
    def chat_list(self):
        """[(key, titulo, preview, ts, unread)] ordenada."""
        items = []
        chans = self.mesh.channels()
        chan_names = dict(chans)
        with self.store.lock:
            convs = {k: dict(v, msgs=list(v["msgs"]))
                     for k, v in self.store.convs.items()}
        for idx, name in chans:
            c = convs.get(("ch", idx), {"msgs": [], "unread": 0, "last": 0})
            items.append((("ch", idx), f"# {name}", c))
        for key, c in convs.items():
            if key[0] == "ch" and key[1] not in chan_names:
                items.append((key, f"# Canal {key[1]}", c))
            elif key[0] == "dm":
                items.append((key, self.mesh.name(key[1]), c))
        pinned = items[:1]
        rest = sorted(items[1:], key=lambda it: -it[2]["last"])
        out = []
        for key, title, c in pinned + rest:
            last = c["msgs"][-1] if c["msgs"] else None
            if last:
                who = "Tú" if last.get("mine") else self.mesh.name(last["from"])
                prev = f"{who}: {last['text']}"
            else:
                prev = "Sin mensajes"
            out.append((key, title, prev, c["last"], c["unread"]))
        return out

    def node_list(self):
        me = self.mesh.my_id()
        out = [n for nid, n in self.mesh.nodes().items() if nid != me]
        out.sort(key=lambda n: -(self.mesh.last_heard(n) or 0))
        return out

    def conv_title(self, key):
        if key[0] == "dm":
            return f"DM · {self.mesh.name(key[1], long=True)}"
        return "# " + dict(self.mesh.channels()).get(key[1],
                                                     f"Canal {key[1]}")

    # ---------------- entrada ----------------
    def on_key(self, k):
        if k.nav == "quit":
            self.running = False
            return
        if self.modal:
            self._key_modal(k)
            return
        if self.view == "conv":
            self._key_conv(k)
        else:
            self._key_tabs(k)

    def _key_tabs(self, k):
        # En las listas no se escribe: F/X/Z/C mueven también sin Fn
        if k.char and k.char.lower() in "fxzc":
            k = Key(nav={"f": "up", "x": "down", "z": "left",
                         "c": "right"}[k.char.lower()], code=k.code)
        if k.nav == "esc":
            self.running = False
        elif k.nav in ("tab", "right"):
            self.tab = (self.tab + 1) % len(TABS)
        elif k.nav == "left":
            self.tab = (self.tab - 1) % len(TABS)
        elif k.nav in ("up", "down", "pgup", "pgdn"):
            n = len(self.chat_list()) if self.tab == 0 else \
                len(self.node_list()) if self.tab == 1 else 0
            step = {"up": -1, "down": 1, "pgup": -4, "pgdn": 4}[k.nav]
            if n:
                self.sel[self.tab] = max(0, min(n - 1,
                                                self.sel[self.tab] + step))
        elif self.tab == 2 and k.char and k.char.lower() in "npst":
            c = k.char.lower()
            if c == "t":
                opts = TIMEOUTS
                cur = self.settings.timeout
                i = opts.index(cur) if cur in opts else 0
                self.settings.timeout = opts[(i + 1) % len(opts)]
                self.settings.save()
            elif c == "n":
                u = (self.mesh.my_node() or {}).get("user", {})
                self.modal = {"kind": "edit", "step": 0,
                              "vals": [u.get("longName", ""),
                                       u.get("shortName", "")]}
            elif c == "s":
                self.settings.sound = not self.settings.sound
                self.settings.save()
                if self.settings.sound and self.beeper:
                    self.beeper.last = 0
                    self.beeper.beep()     # pitido de prueba
            else:
                self.private_channel_action()
        elif k.nav == "enter" or (k.char and k.char in "123"):
            if k.char:
                self.tab = int(k.char) - 1
                return
            if self.tab == 0:
                items = self.chat_list()
                if items:
                    self.open_conv(items[min(self.sel[0], len(items) - 1)][0])
            elif self.tab == 1:
                nodes = self.node_list()
                if nodes:
                    n = nodes[min(self.sel[1], len(nodes) - 1)]
                    nid = n.get("user", {}).get("id")
                    if nid:
                        self.open_conv(("dm", nid))

    def open_conv(self, key):
        self.view, self.conv_key, self.scroll = "conv", key, 0
        self.mesh.active_key = key
        self.store.read_all(key)

    def _key_conv(self, k):
        if k.nav == "esc":
            self.view = "tabs"
            self.mesh.active_key = None
            self.store.read_all(self.conv_key)
        elif k.nav == "back":
            self.draft = self.draft[:-1]
        elif k.nav == "tab":
            self.modal = {"kind": "quick", "sel": 0}
        elif k.nav == "enter":
            text = self.draft.strip()
            if text:
                self.mesh.send(self.conv_key, text)
                self.draft, self.scroll = "", 0
        elif k.nav in ("up", "pgup"):
            self.scroll += 15 if k.nav == "up" else 60
        elif k.nav in ("down", "pgdn"):
            self.scroll = max(0, self.scroll - (15 if k.nav == "down" else 60))
        elif k.char:
            cand = self.draft + k.char
            if len(cand.encode("utf-8")) <= MAX_TEXT_BYTES:
                self.draft = cand

    # ---------------- render ----------------
    def render(self):
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        if self.keytest is not None and self.view == "keys":
            self._draw_keys(d)
        elif self.view == "conv":
            self._draw_conv(d)
        else:
            self._draw_header_tabs(d)
            [self._draw_chats, self._draw_nodes, self._draw_status][self.tab](d)
        self._draw_toast(d)
        if self.modal:
            self._draw_modal(img, d)
        return img

    # ---------------- ventanas emergentes ----------------
    def _run_bg(self, busy_text, fn):
        """Ejecuta fn() en otro hilo mostrando 'busy'; fn devuelve modal."""
        self.modal = {"kind": "busy", "text": busy_text}

        def work():
            try:
                result = fn()
            except Exception as e:  # noqa: BLE001
                result = {"kind": "info", "text": "Error", "sub": str(e)[:90]}
            self.modal = result
            self.mesh._wake()
        threading.Thread(target=work, daemon=True).start()

    def private_channel_action(self):
        if self.mesh.iface is None:
            self.modal = {"kind": "info", "text": "Sin conexión",
                          "sub": "Espera a que conecte con meshtasticd"}
            return

        def fn():
            pc = self.mesh.private_channel()
            if pc is None:
                idx, err = self.mesh.create_private("Privado")
                if err:
                    return {"kind": "info", "text": "No se pudo crear",
                            "sub": err}
                time.sleep(1)
                pc = (idx, "Privado")
            return {"kind": "qr", "name": pc[1],
                    "url": self.mesh.channel_url(pc[0])}
        self._run_bg("Preparando canal privado…", fn)

    def _key_modal(self, k):
        m = self.modal
        kind = m["kind"]
        if kind == "busy":
            return
        if k.nav == "esc":
            self.modal = None
            return
        if kind in ("info", "qr"):
            if k.nav == "enter":
                self.modal = None
            return
        if kind == "quick":
            n = len(self.settings.quick)
            if k.nav in ("up", "down"):
                m["sel"] = (m["sel"] + (1 if k.nav == "down" else -1)) % n
            elif k.char and k.char.isdigit() and 1 <= int(k.char) <= n:
                m["sel"] = int(k.char) - 1
                k = Key(nav="enter")
            if k.nav == "enter":
                self.modal = None
                self.mesh.send(self.conv_key, self.settings.quick[m["sel"]])
                self.scroll = 0
            return
        if kind == "edit":
            step = m["step"]
            val = m["vals"][step]
            limit = 39 if step == 0 else 4
            if k.nav == "back":
                m["vals"][step] = val[:-1]
            elif k.char and k.char != "\n":
                cand = val + k.char
                if (step == 0 and len(cand.encode("utf-8")) <= limit) or \
                        (step == 1 and len(cand) <= limit):
                    m["vals"][step] = cand
            elif k.nav == "enter":
                if not val.strip():
                    return
                if step == 0:
                    m["step"] = 1
                    if not m["vals"][1]:
                        m["vals"][1] = val.strip()[:4]
                    return
                long_name, short = (v.strip() for v in m["vals"])

                def fn():
                    err = self.mesh.set_owner(long_name, short)
                    if err:
                        return {"kind": "info", "text": "No se pudo cambiar",
                                "sub": err}
                    return {"kind": "info", "text": "Nombre cambiado",
                            "sub": f"{short} · {long_name}"}
                self._run_bg("Guardando nombre…", fn)

    def _box(self, d, w, h):
        x0, y0 = (W - w) // 2, (H - h) // 2
        d.rounded_rectangle((x0, y0, x0 + w, y0 + h), radius=8, fill=PANEL,
                            outline=ACCENT, width=1)
        return x0, y0

    def _draw_modal(self, img, d):
        m = self.modal
        kind = m["kind"]
        if kind in ("busy", "info"):
            x0, y0 = self._box(d, 260, 64)
            d.text((x0 + 12, y0 + 10), ellipsize(F_BOLD, m["text"], 236),
                   font=F_BOLD, fill=ACCENT if kind == "busy" else TEXT)
            if m.get("sub"):
                for i, ln in enumerate(wrap_px(F_SMALL, m["sub"], 236)[:2]):
                    d.text((x0 + 12, y0 + 30 + i * 12), ln, font=F_SMALL,
                           fill=DIM)
            if kind == "info":
                d.text((x0 + 248 - text_w(F_SMALL, "OK"), y0 + 48), "OK",
                       font=F_SMALL, fill=ACCENT)
        elif kind == "quick":
            items = self.settings.quick
            rows = min(len(items), 8)
            sel = m["sel"]
            first = max(0, min(sel - rows // 2, len(items) - rows))
            h = 20 + rows * 15
            x0, y0 = self._box(d, 230, h)
            d.text((x0 + 10, y0 + 4), "Respuesta rápida", font=F_TAB,
                   fill=ACCENT)
            for i, txt in enumerate(items[first:first + rows]):
                y = y0 + 18 + i * 15
                idx = first + i
                if idx == sel:
                    d.rectangle((x0 + 4, y, x0 + 226, y + 14), fill=SEL)
                d.text((x0 + 10, y + 1), f"{idx + 1}  "
                       + ellipsize(F_BODY, txt, 190), font=F_BODY,
                       fill=TEXT if idx == sel else DIM)
        elif kind == "edit":
            step = m["step"]
            label = "Nombre largo" if step == 0 else "Nombre corto (4 letras)"
            x0, y0 = self._box(d, 280, 78)
            d.text((x0 + 12, y0 + 8), "Tu nombre en la malla", font=F_BOLD,
                   fill=ACCENT)
            d.text((x0 + 12, y0 + 26), label, font=F_SMALL, fill=DIM)
            d.rectangle((x0 + 10, y0 + 40, x0 + 270, y0 + 58), fill=BG)
            shown = m["vals"][step]
            while shown and text_w(F_BODY, shown + "▏") > 252:
                shown = shown[1:]
            d.text((x0 + 14, y0 + 42), shown + "▏", font=F_BODY, fill=TEXT)
            hint = "OK siguiente" if step == 0 else "OK guardar"
            d.text((x0 + 12, y0 + 62), hint + " · ESC cancelar",
                   font=F_SMALL, fill=DIM)
        elif kind == "qr":
            self._draw_qr(img, d, m)

    def _draw_qr(self, img, d, m):
        d.rectangle((0, 0, W, H), fill=BG)
        try:
            import qrcode
            qr = qrcode.QRCode(border=0,
                               error_correction=qrcode.constants.ERROR_CORRECT_L)
            qr.add_data(m["url"])
            qr.make(fit=True)
            matrix = qr.get_matrix()
        except Exception:  # noqa: BLE001
            matrix = None
        if matrix:
            n = len(matrix)
            scale = max(1, (H - 8) // (n + 2))
            size = (n + 2) * scale
            x0, y0 = 4, (H - size) // 2
            d.rectangle((x0, y0, x0 + size - 1, y0 + size - 1),
                        fill=(255, 255, 255))
            for r, row in enumerate(matrix):
                for c, on in enumerate(row):
                    if on:
                        px, py = x0 + (c + 1) * scale, y0 + (r + 1) * scale
                        d.rectangle((px, py, px + scale - 1, py + scale - 1),
                                    fill=(0, 0, 0))
            tx = x0 + size + 10
        else:
            tx = 8
        tw = W - tx - 6
        y = 8
        d.text((tx, y), ellipsize(F_BOLD, "Canal: " + m["name"], tw),
               font=F_BOLD, fill=ACCENT)
        y += 20
        msg = ("Escanéalo con la app Meshtastic del móvil conectado al otro "
               "nodo para unirlo a este canal privado.") if matrix else \
            ("Falta el paquete python3-qrcode. Enlace del canal: "
             + m["url"])
        for ln in wrap_px(F_SMALL, msg, tw)[:9]:
            d.text((tx, y), ln, font=F_SMALL, fill=TEXT)
            y += 12
        d.text((tx, H - 16), "OK / ESC cerrar", font=F_SMALL, fill=DIM)

    def _status_icons(self, d, right):
        x = right
        pct, st = battery()
        if pct is not None:
            s = f"{pct}%" + ("+" if st.lower().startswith("charg") else "")
            col = RED if pct < 15 else (YELLOW if pct < 30 else TEXT)
            x -= text_w(F_SMALL, s) + 4
            d.text((x, 3), s, font=F_SMALL, fill=col)
        conn = self.mesh.iface is not None
        x -= 10
        d.ellipse((x, 6, x + 6, 12), fill=GREEN if conn else RED)
        clock = time.strftime("%H:%M")
        x -= text_w(F_SMALL, clock) + 6
        d.text((x, 3), clock, font=F_SMALL, fill=DIM)
        return x

    def _draw_header_tabs(self, d):
        d.rectangle((0, 0, W, HEADER_H - 1), fill=PANEL)
        x = 4
        unread = sum(it[4] for it in self.chat_list())
        for i, name in enumerate(TABS):
            label = name + (f" {unread}" if i == 0 and unread else "")
            tw = text_w(F_TAB, label)
            if i == self.tab:
                d.rounded_rectangle((x - 3, 2, x + tw + 3, HEADER_H - 3),
                                    radius=4, fill=SEL)
                d.text((x, 3), label, font=F_TAB, fill=ACCENT)
            else:
                d.text((x, 3), label, font=F_TAB, fill=DIM)
            x += tw + 12
        self._status_icons(d, W - 2)

    def _footer(self, d, text):
        y = H - FOOTER_H
        d.rectangle((0, y, W, H), fill=PANEL)
        d.text((4, y + 2), ellipsize(F_SMALL, text, W - 8), font=F_SMALL,
               fill=DIM)

    def _list_window(self, n, sel, rows):
        top = max(0, min(sel - rows // 2, n - rows))
        return top

    def _empty(self, d, line1, line2=""):
        cy = (HEADER_H + H - FOOTER_H) // 2
        d.text(((W - text_w(F_BOLD, line1)) / 2, cy - 14), line1,
               font=F_BOLD, fill=DIM)
        if line2:
            d.text(((W - text_w(F_SMALL, line2)) / 2, cy + 4), line2,
                   font=F_SMALL, fill=DIM)

    def _draw_chats(self, d):
        if self.mesh.iface is None:
            self._empty(d, "Meshtastic: " + self.mesh.status,
                        self.mesh.error[:50] or "Esperando a meshtasticd…")
            self._footer(d, "TAB pestaña · ESC salir")
            return
        items = self.chat_list()
        row_h, top_y = 34, HEADER_H + 1
        rows = (H - FOOTER_H - top_y) // row_h
        sel = min(self.sel[0], max(0, len(items) - 1))
        first = self._list_window(len(items), sel, rows)
        for i, (key, title, prev, ts, unread) in enumerate(
                items[first:first + rows]):
            y = top_y + i * row_h
            if first + i == sel:
                d.rectangle((0, y, W, y + row_h - 2), fill=SEL)
            right = W - 6
            when = ago(ts) if ts else ""
            if unread:
                badge = str(unread)
                bw = max(16, text_w(F_SMALL, badge) + 8)
                d.rounded_rectangle((right - bw, y + 4, right, y + 16),
                                    radius=6, fill=ACCENT)
                d.text((right - bw / 2 - text_w(F_SMALL, badge) / 2, y + 4),
                       badge, font=F_SMALL, fill=BG)
                right -= bw + 4
            if when:
                d.text((right - text_w(F_SMALL, when), y + 4), when,
                       font=F_SMALL, fill=DIM)
                right -= text_w(F_SMALL, when) + 6
            col = ACCENT if key[0] == "ch" else name_color(key[1])
            d.text((6, y + 2), ellipsize(F_BOLD, title, right - 10),
                   font=F_BOLD, fill=col)
            d.text((6, y + 17), ellipsize(F_SMALL, prev, W - 12),
                   font=F_SMALL, fill=TEXT if unread else DIM)
        self._footer(d, "F/X mover · OK abrir · TAB pestaña · ESC salir")

    def _draw_nodes(self, d):
        nodes = self.node_list()
        if not nodes:
            self._empty(d, "Aún no hay nodos",
                        "Aparecerán cuando se oigan por radio")
            self._footer(d, "TAB pestaña · ESC salir")
            return
        me_pos = node_pos(self.mesh.my_node())
        row_h, top_y = 30, HEADER_H + 1
        rows = (H - FOOTER_H - top_y) // row_h
        sel = min(self.sel[1], len(nodes) - 1)
        first = self._list_window(len(nodes), sel, rows)
        for i, n in enumerate(nodes[first:first + rows]):
            y = top_y + i * row_h
            if first + i == sel:
                d.rectangle((0, y, W, y + row_h - 2), fill=SEL)
            u = n.get("user", {})
            nid = u.get("id", "?")
            short = u.get("shortName", "?")
            heard = self.mesh.last_heard(n)
            fresh = heard and now() - heard < 7200
            d.ellipse((6, y + 7, 12, y + 13), fill=GREEN if fresh else DIM)
            when = ago(heard)
            d.text((W - 6 - text_w(F_SMALL, when), y + 3), when,
                   font=F_SMALL, fill=DIM)
            d.text((17, y + 1), short, font=F_BOLD, fill=name_color(nid))
            lx = 17 + text_w(F_BOLD, short) + 6
            d.text((lx, y + 2), ellipsize(F_SMALL, u.get("longName", nid),
                                          W - 50 - lx),
                   font=F_SMALL, fill=TEXT)
            bits = []
            if n.get("snr") is not None:
                bits.append(f"SNR {n['snr']:.1f}")
            hops = n.get("hopsAway")
            if hops is not None:
                bits.append("directo" if hops == 0 else f"{hops} saltos")
            pos = node_pos(n)
            if pos and me_pos:
                km = haversine_km(me_pos, pos)
                bits.append(f"{km:.1f} km" if km >= 1 else
                            f"{int(km * 1000)} m")
            bl = (n.get("deviceMetrics") or {}).get("batteryLevel")
            if bl is not None:
                bits.append("USB" if bl > 100 else f"bat {bl}%")
            d.text((17, y + 15), ellipsize(F_SMALL, " · ".join(bits) or nid,
                                           W - 24),
                   font=F_SMALL, fill=DIM)
        self._footer(d, "F/X mover · OK mensaje privado · TAB pestaña")

    def _draw_status(self, d):
        me = self.mesh.my_node() or {}
        u = me.get("user", {})
        rows = []
        if self.mesh.iface is None:
            rows.append(("Meshtastic", self.mesh.status, RED))
        else:
            rows.append(("Nodo", f"{u.get('shortName', '?')} · "
                                 f"{u.get('longName', '')} · "
                                 f"{u.get('id', '')}", TEXT))
            rows.append(("Radio", f"{self.mesh.region()} · "
                                  f"{self.mesh.preset_name()}", TEXT))
        pct, st = battery()
        if pct is not None:
            est = {"Charging": "cargando", "Discharging": "descargando",
                   "Full": "llena"}.get(st, st.lower())
            rows.append(("Batería", f"{pct}% {est}".strip(),
                         RED if pct < 15 else TEXT))
        pos = me.get("position") or {}
        mp = node_pos(me)
        sats = pos.get("satsInView")
        if mp:
            g = f"{mp[0]:.4f}, {mp[1]:.4f}"
            if sats:
                g += f" · {sats} sat"
            rows.append(("GPS", g, GREEN))
        else:
            rows.append(("GPS", "sin posición" + (f" · {sats} sat"
                                                  if sats else ""), YELLOW))
        nodes = self.node_list()
        act = sum(1 for n in nodes
                  if (self.mesh.last_heard(n) or 0) > now() - 7200)
        rows.append(("Nodos", f"{len(nodes)} conocidos · {act} activos (2h)",
                     TEXT))
        util = (me.get("deviceMetrics") or {}).get("channelUtilization")
        if util is not None:
            rows.append(("Canal", f"ocupación {util:.1f}%", TEXT))
        snd = "activado" if self.settings.sound else "silencio"
        to = self.settings.timeout
        scr = "siempre encendida" if not to else \
            (f"se apaga a los {to} s" if to < 60 else
             f"se apaga a los {to // 60} min")
        rows.append(("Sonido", snd, TEXT if self.settings.sound else DIM))
        rows.append(("Pantalla", scr, TEXT))
        y = HEADER_H + 2
        for label, value, col in rows[:8]:
            d.text((6, y + 1), label, font=F_SMALL, fill=DIM)
            d.text((62, y - 1), ellipsize(F_BODY, value, W - 68),
                   font=F_BODY, fill=col)
            y += 15
        self._footer(d, "N nombre · P canal · S sonido · T pantalla")

    def _draw_conv(self, d):
        key = self.conv_key
        d.rectangle((0, 0, W, HEADER_H - 1), fill=PANEL)
        d.text((4, 2), "‹", font=F_BOLD, fill=DIM)
        right = self._status_icons(d, W - 2)
        title = ellipsize(F_TAB, self.conv_title(key), right - 22)
        d.text((14, 3), title, font=F_TAB,
               fill=ACCENT if key[0] == "ch" else name_color(key[1]))
        with self.store.lock:
            msgs = list(self.store.conv(key)["msgs"])
        # Construir lineas (de mas antigua a mas nueva)
        lines = []   # (texto, fuente, color, alinear_derecha, marca)
        inner = W - 16
        for m in msgs:
            hh = time.strftime("%H:%M", time.localtime(m["t"]))
            if m.get("mine"):
                mark = STATUS_MARK.get(m.get("status", "unknown"),
                                       ("", DIM))
                body = wrap_px(F_BODY, m["text"], inner - 30)
                lines.append((f"Tú · {hh}", F_SMALL, DIM, True, mark))
                for ln in body:
                    lines.append((ln, F_BODY, ACCENT, True, None))
            else:
                who = self.mesh.name(m["from"])
                meta = f"{who} · {hh}"
                if m.get("snr") is not None:
                    meta += f" · SNR {m['snr']:.0f}"
                lines.append((meta, F_SMALL, name_color(m["from"]), False,
                              None))
                for ln in wrap_px(F_BODY, m["text"], inner - 30):
                    lines.append((ln, F_BODY, TEXT, False, None))
        top_y, bottom_y = HEADER_H + 2, H - FOOTER_H - 2
        line_h = {F_SMALL: 12, F_BODY: 15}
        # ajustar scroll
        total_h = sum(line_h[f] for _, f, *_ in lines)
        avail = bottom_y - top_y
        max_scroll = max(0, total_h - avail)
        self.scroll = min(self.scroll, max_scroll)
        y = bottom_y + self.scroll
        for text, font, col, right, mark in reversed(lines):
            y -= line_h[font]
            if y > bottom_y or y + line_h[font] < top_y:
                continue
            if y < top_y:
                break
            tw = text_w(font, text)
            if right:
                x = W - 8 - tw
                if mark:
                    mw = text_w(F_SMALL, mark[0])
                    d.text((x - mw - 4, y), mark[0], font=F_SMALL,
                           fill=mark[1])
            else:
                x = 8
            d.text((x, y), text, font=font, fill=col)
        if not msgs:
            self._empty(d, "Sin mensajes todavía",
                        "Escribe abajo y pulsa OK")
        # caja de texto
        y = H - FOOTER_H
        d.rectangle((0, y, W, H), fill=PANEL)
        if self.draft:
            shown = self.draft
            while text_w(F_SMALL, shown + "▏") > W - 40:
                shown = shown[1:]
            d.text((4, y + 2), shown + "▏", font=F_SMALL, fill=TEXT)
            left = MAX_TEXT_BYTES - len(self.draft.encode("utf-8"))
            if left < 50:
                d.text((W - 4 - text_w(F_SMALL, str(left)), y + 2), str(left),
                       font=F_SMALL, fill=YELLOW if left > 10 else RED)
        else:
            d.text((4, y + 2), "Escribe… OK enviar · TAB rápidas · ESC volver",
                   font=F_SMALL, fill=DIM)
        if self.scroll:
            d.text((W - 14, HEADER_H + 2), "↑", font=F_SMALL, fill=YELLOW)

    def _draw_toast(self, d):
        with self.store.lock:
            toast = self.store.toast
        if not toast or toast[1] < now():
            return
        # Aviso en la barra superior: no tapa la conversacion.
        d.rectangle((0, 0, W, HEADER_H - 1), fill=ACCENT)
        text = ellipsize(F_TAB, "✉ " + toast[0], W - 8)
        d.text((4, 3), text, font=F_TAB, fill=BG)

    def _draw_keys(self, d):
        d.text((6, 4), "Prueba de teclado (Ctrl+Q salir)", font=F_BOLD,
               fill=ACCENT)
        y = 24
        for line in self.keytest[-9:]:
            d.text((6, y), line, font=F_SMALL, fill=TEXT)
            y += 15


# ------------------------------------------------------------------- main ---
def main(argv):
    host = "localhost"
    png_dir = None
    keytest = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--host" and i + 1 < len(argv):
            host, i = argv[i + 1], i + 1
        elif a == "--png" and i + 1 < len(argv):
            png_dir, i = argv[i + 1], i + 1
        elif a == "--keys":
            keytest = True
        elif a in ("-h", "--help"):
            print(__doc__)
            return 0
        i += 1

    rfd, wfd = os.pipe()
    os.set_blocking(rfd, False)
    os.set_blocking(wfd, False)

    def wake():
        try:
            os.write(wfd, b"x")
        except OSError:
            pass

    try:
        display = PngDisplay(png_dir) if png_dir else FramebufferDisplay()
    except OSError as e:
        print(f"No puedo abrir la pantalla (/dev/fb0): {e}", file=sys.stderr)
        print("¿Está tu usuario en el grupo 'video'? Reinicia tras instalar.",
              file=sys.stderr)
        return 1
    kb = Keyboard()
    store = Store(wake)
    mesh = Mesh(store, host, wake)
    settings = Settings()
    beeper = Beeper()
    backlight = Backlight(getattr(display, "fd", None))
    activity = {"t": now()}

    def on_message():
        activity["t"] = now()          # un mensaje nuevo enciende la pantalla
        if settings.sound:
            beeper.beep()
    mesh.on_message = on_message
    app = App(display, kb, mesh, store, settings)
    app.beeper = beeper
    if keytest:
        app.view = "keys"
    else:
        mesh.start()

    last_draw = 0.0
    last_save = now()
    try:
        app.display.show(app.render())
        while app.running:
            try:
                ready, _, _ = select.select(kb.fds + [rfd], [], [], 1.0)
            except (OSError, ValueError):
                ready = []
            dirty = False
            for fd in ready:
                if fd == rfd:
                    try:
                        os.read(rfd, 4096)
                    except OSError:
                        pass
                    dirty = True
                    continue
                for code, value in kb.read(fd):
                    k = kb.translate(code, value)
                    if keytest:
                        if value == 1:
                            app.keytest.append(
                                f"code={code}  -> {k!r}"[:60])
                            dirty = True
                        if k and k.nav == "quit":
                            app.running = False
                        continue
                    if k is not None and (k.nav or k.char):
                        activity["t"] = now()
                        if backlight.is_off:
                            dirty = True       # la tecla solo despierta
                            continue
                        app.on_key(k)
                        dirty = True
            t = now()
            to = settings.timeout
            if backlight.is_off and t - activity["t"] < 1:
                backlight.on()
                dirty = True
            elif (not backlight.is_off and to and not keytest
                  and t - activity["t"] > to):
                if not backlight.off():
                    # sin permiso sobre la retroiluminacion: al menos negro
                    app.display.show(Image.new("RGB", (W, H), (0, 0, 0)))
            if not backlight.is_off and (dirty or t - last_draw > 5):
                app.display.show(app.render())
                last_draw = t
            if t - last_save > 10:
                store.save()
                last_save = t
    except KeyboardInterrupt:
        pass
    finally:
        store.save()
        mesh.close()
        backlight.on()
        app.display.close()
        for fd in kb.fds:
            try:
                os.close(fd)
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
