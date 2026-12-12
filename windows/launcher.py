"""Dante Visualizer for Windows.

The Windows counterpart of the Mac app (mac/Sources): starts the netaudio daemon, the diagram
server and the metering helper, opens the diagram in its own window (Microsoft Edge in app
mode, which every Windows 10 and 11 PC has), and puts a tray icon by the clock for the things
the Mac app keeps in its menus: the network port, Live signal levels, the logs, and Quit.
Closing the window quits, as on the Mac, and quitting tells every device to stop sending levels.

Installed layout (see windows/build.ps1):
    <install dir>\\python\\              private Python with netaudio (pythonw.exe runs this file)
    <install dir>\\engine\\              web\\, server\\, probe\\, windows\\ (read-only)
    %LOCALAPPDATA%\\Dante Visualizer\\
        data\\      live_snapshot.json, levels.json, workspaces\\
        logs\\      launcher.log, server.log, daemon.log, meter.log, refresh.log
        Monitor\\   the Monitor view's history
        window\\    the window's own Edge profile (kept apart from the person's browser)
        settings.json

From a checkout, for testing: `python windows\\launcher.py` (netaudio installed in that Python).
`--smoke` starts everything without a window or tray, checks the page loads, and stops.
"""
import ctypes
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

WINDOWS = sys.platform == "win32"
HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent                                     # web\, server\, probe\
BUNDLED_PY = ENGINE.parent / "python" / "python.exe"     # only in an installed copy
PYTHON = BUNDLED_PY if BUNDLED_PY.is_file() else Path(sys.executable)
if PYTHON.name.lower() == "pythonw.exe":
    PYTHON = PYTHON.with_name("python.exe")             # children log to files, they don't need a window

SUPPORT = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Dante Visualizer"
DATA, LOGS, MONITOR = SUPPORT / "data", SUPPORT / "logs", SUPPORT / "Monitor"
SETTINGS = SUPPORT / "settings.json"

DAEMON_PORT = 4780
DAEMON_METERING_PORT = "8772"     # Dante Controller holds 8752 (see the Mac Engine.swift)
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200

sys.path.insert(0, str(ENGINE / "probe"))
import dante_iface  # noqa: E402
import netif  # noqa: E402


class ProcessJob:
    """A Windows job object holding every process the engine starts, and whatever those start
    in turn (the server's snapshot refresh runs through cmd.exe, for one). Killing a process
    on Windows leaves its children running; they keep the app's files locked, so the
    uninstaller can't remove them. kill_all() ends the whole tree, and so does the launcher
    quitting, even if it crashes (KILL_ON_JOB_CLOSE). Does nothing on other systems."""

    def __init__(self):
        self.handle = None
        if not WINDOWS:
            return
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
        k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        k32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        self.k32 = k32

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOps", "WriteOps", "OtherOps",
                                                       "ReadBytes", "WriteBytes", "OtherBytes")]

        class EXTENDED(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        handle = k32.CreateJobObjectW(None, None)
        if not handle:
            log(f"couldn't create a job object: {ctypes.get_last_error()}")
            return
        info = EXTENDED()
        info.Basic.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):  # extended limits
            log(f"couldn't set up the job object: {ctypes.get_last_error()}")
        self.handle = handle

    def add(self, p):
        if self.handle and not self.k32.AssignProcessToJobObject(self.handle, int(p._handle)):
            log(f"couldn't add pid {p.pid} to the job object: {ctypes.get_last_error()}")

    def kill_all(self):
        """End every process still in the job. The job stays usable for the next start."""
        if self.handle:
            self.k32.TerminateJobObject(self.handle, 1)


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    try:
        with open(LOGS / "launcher.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    if sys.stdout:
        try:
            print(line, flush=True)
        except Exception:
            pass


def http_ok(url, timeout=0.5):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def post_json(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=2).close()
    except Exception as e:
        log(f"POST {url} failed: {e}")


def free_port(preferred):
    def bind(port):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            return s.getsockname()[1]
        except OSError:
            return None
        finally:
            s.close()
    for p in preferred:
        got = bind(p)
        if got:
            return got
    return bind(0) or preferred[0]


class Settings:
    def __init__(self):
        try:
            self.data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except Exception:
            self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        try:
            SETTINGS.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        except OSError as e:
            log(f"could not save settings: {e}")


class Engine:
    """Starts and stops the Python side, as Engine.swift does on the Mac.

    With the netaudio daemon (the normal case) the server follows its live event stream and the
    metering helper only listens (--dry-run). Without it, the server re-reads a snapshot every
    10 s and the helper does all the metering.
    """

    def __init__(self, settings):
        self.settings = settings
        self.port = 0
        self.server = None
        self.daemon = None
        self.daemon_iface = None
        self.daemon_addr = None
        self.using_daemon = False
        self.meter_thread = None
        self.meter = None
        self.meter_stop = threading.Event()
        self.stopping = False
        self.status = "Starting…"
        self.error = None
        self.job = ProcessJob()

    # ---- settings
    @property
    def interface_override(self):
        return self.settings.get("interface")

    @property
    def metering_wanted(self):
        return self.settings.get("metering", True)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/"

    def interface_in_use(self):
        try:
            snap = json.loads((DATA / "live_snapshot.json").read_text(encoding="utf-8"))
            return (snap.get("interface") or {}).get("name")
        except Exception:
            return None

    # ---- processes
    def env(self, extra=None):
        env = dict(os.environ)
        env.update({"DV_PYTHON": str(PYTHON), "DV_DATA": str(DATA), "DV_ENGINE": str(ENGINE),
                    "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1", "DV_STOP_ON_STDIN": "1"})
        if PYTHON == BUNDLED_PY:
            # Never write into Program Files, and ignore any Python the person has set up.
            env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"})
            env.pop("PYTHONPATH", None)
            env.pop("PYTHONHOME", None)
        if self.interface_override:
            env["DANTE_IF"] = self.interface_override
        else:
            env.pop("DANTE_IF", None)
        env.update(extra or {})
        return env

    def launch(self, args, logname, extra_env=None, stdin=True):
        logf = open(LOGS / logname, "ab")
        kw = {"creationflags": CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP} if WINDOWS else {}
        p = subprocess.Popen([str(a) for a in args], cwd=str(ENGINE), env=self.env(extra_env),
                             stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                             stdout=logf, stderr=subprocess.STDOUT, **kw)
        logf.close()
        self.job.add(p)
        return p

    @staticmethod
    def stop_process(p, seconds):
        """Close stdin (our "please stop": the server and helper release metering first), then kill."""
        if not p or p.poll() is not None:
            return
        try:
            if p.stdin:
                p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(seconds)
        except subprocess.TimeoutExpired:
            p.kill()
            try:
                p.wait(2)
            except subprocess.TimeoutExpired:
                pass

    # ---- start / stop
    def start(self):
        self.stopping = False
        self.error = None
        for d in (DATA, LOGS, MONITOR):
            d.mkdir(parents=True, exist_ok=True)
        want, had = self.interface_override, self.interface_in_use()
        if want and had and want != had:
            self.forget_network()
        self.status = "Starting…"
        self.port = free_port(range(8770, 8780))
        found = self.start_daemon()
        self.using_daemon = found != "failed"
        log(f"daemon: {found}; python {PYTHON}")
        self.start_server()
        self.start_meter()
        if self.using_daemon:
            threading.Thread(target=self.supervise_daemon, daemon=True, name="daemon-supervisor").start()
        for _ in range(150):
            if self.server.poll() is not None:
                break
            if http_ok(self.url + "index.html"):
                self.status = "Running"
                return True
            time.sleep(0.2)
        self.error = "The diagram server didn't start. See server.log in the logs folder."
        self.status = "Failed"
        return False

    def stop(self):
        self.stopping = True
        self.stop_meter()
        self.stop_process(self.server, 5)       # with the daemon, the server releases metering first
        self.server = None
        if self.daemon and self.daemon.poll() is None:
            self.daemon.terminate()
            try:
                self.daemon.wait(3)
            except subprocess.TimeoutExpired:
                pass
        self.daemon = None
        self.job.kill_all()                     # anything they left behind (the snapshot refresh, say)

    def forget_network(self):
        for f in ("live_snapshot.json", "levels.json"):
            try:
                (DATA / f).unlink()
            except OSError:
                pass

    def switch_interface(self, name):
        self.settings.set("interface", name)
        self.stop()
        self.forget_network()
        return self.start()

    # ---- daemon
    @staticmethod
    def daemon_exe():
        spec = importlib.util.find_spec("netaudio") if PYTHON == Path(sys.executable) else None
        if spec and spec.origin:
            base = Path(spec.origin).parent
        else:
            base = PYTHON.parent / "Lib" / "site-packages" / "netaudio"
        return base / "bin" / ("netaudio-daemon.exe" if WINDOWS else "netaudio-daemon")

    @staticmethod
    def daemon_answers():
        return http_ok(f"http://127.0.0.1:{DAEMON_PORT}/devices")

    def start_daemon(self):
        if self.daemon_answers():
            return "running"
        # Pin it to the Dante port, as on the Mac: unpinned it trips over other link-local ports.
        iface = dante_iface.detect(self.interface_override or "")
        if not iface:
            return "no-network"
        exe = self.daemon_exe()
        if not exe.is_file():
            log(f"netaudio daemon not found at {exe}")
            return "failed"
        try:
            d = self.launch([exe, "--port", DAEMON_PORT, "--interface", netif.daemon_name(iface)], "daemon.log",
                            {"NETAUDIO_METERING_PORT": DAEMON_METERING_PORT, "RUST_LOG": "warn"}, stdin=False)
        except OSError as e:
            log(f"daemon didn't start: {e}")
            return "failed"
        for _ in range(40):
            if d.poll() is not None:
                break
            if self.daemon_answers():
                self.daemon, self.daemon_iface, self.daemon_addr = d, iface, netif.ipv4(iface)
                return "running"
            time.sleep(0.25)
        if d.poll() is None:
            d.terminate()
        return "failed"

    def supervise_daemon(self):
        """Every 5 s: start the daemon once a Dante network appears, start it again if it stopped,
        restart it when its port's address changes. Three failures in a row: fall back to the helper."""
        failures = 0
        while self.using_daemon and not self.stopping and self.server and self.server.poll() is None:
            time.sleep(5)
            if self.stopping:
                return
            d = self.daemon
            if d and d.poll() is None and self.daemon_iface:
                addr = netif.ipv4(self.daemon_iface)
                if addr is None or addr == self.daemon_addr:
                    continue
                log(f"Dante port {self.daemon_iface} changed address {self.daemon_addr} -> {addr}; restarting the daemon")
                d.terminate()
                try:
                    d.wait(3)
                except subprocess.TimeoutExpired:
                    d.kill()
                self.daemon = None
            elif self.daemon_answers():
                continue
            got = self.start_daemon()
            if got == "failed":
                failures += 1
                if failures >= 3:
                    log("the netaudio daemon won't start; the metering helper takes over")
                    self.using_daemon = False
                    self.stop_meter()
                    self.start_meter()
                    return
            else:
                failures = 0

    # ---- server
    def start_server(self):
        refresh = f'"{PYTHON}" "{ENGINE / "probe" / "refresh_snapshot.py"}"'
        args = [PYTHON, ENGINE / "server" / "serve.py",
                "--snapshot", DATA / "live_snapshot.json",
                "--refresh-cmd", refresh, "--refresh", "10",
                "--port", self.port,
                "--levels", DATA / "levels.json",
                "--monitor-data", MONITOR]
        if self.using_daemon:
            args += ["--daemon", f"http://127.0.0.1:{DAEMON_PORT}"]
            if self.metering_wanted:
                args.append("--metering")
        self.server = self.launch(args, "server.log")

    # ---- metering
    def set_metering(self, on):
        self.settings.set("metering", on)
        if self.using_daemon:
            post_json(self.url + "api/app-levels", {"on": on})
        else:
            self.stop_meter()
            self.start_meter()

    def start_meter(self):
        """The helper: listen-only with the daemon; does all the metering without it (when wanted)."""
        if not self.using_daemon and not self.metering_wanted:
            return
        self.meter_stop.clear()
        dry = self.using_daemon
        self.meter_thread = threading.Thread(target=self.meter_loop, args=(dry,), daemon=True, name="meter")
        self.meter_thread.start()

    def meter_loop(self, dry_run):
        """run_meter_daemon.sh for Windows: follow the Dante port, restart the helper when it changes (exit 3)."""
        chosen = self.interface_override
        while not self.meter_stop.is_set():
            iface = dante_iface.detect(chosen or "")
            if not iface:
                self.meter_stop.wait(3)
                continue
            extra = {"DANTE_IF": iface, "PYTHONPATH": str(ENGINE / "probe" / "shim")}
            if chosen:
                extra["DANTE_IF_FIXED"] = "1"
            self.meter = self.launch([PYTHON, ENGINE / "probe" / "meter_daemon.py"] + (["--dry-run"] if dry_run else []),
                                     "meter.log", extra)
            rc = self.meter.wait()
            if rc != 3 or self.meter_stop.is_set():
                return
            log("Dante port changed or gone; restarting the metering helper in 3 s")
            self.meter_stop.wait(3)

    def stop_meter(self):
        self.meter_stop.set()
        self.stop_process(self.meter, 4)       # the helper sends "stop metering" first
        if self.meter_thread:
            self.meter_thread.join(5)
        self.meter = self.meter_thread = None


# ---------------------------------------------------------------- window

def find_edge():
    candidates = []
    try:
        import winreg
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as k:
                    candidates.append(winreg.QueryValue(k, None))
            except OSError:
                pass
    except ImportError:
        pass
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        if os.environ.get(var):
            candidates.append(os.path.join(os.environ[var], "Microsoft", "Edge", "Application", "msedge.exe"))
    return next((c for c in candidates if c and os.path.isfile(c)), None)


def open_window(url):
    """Edge in app mode with its own profile, so it is a separate process we can wait on.
    Returns the process, or None when it fell back to the default browser."""
    edge = find_edge()
    if not edge:
        webbrowser.open(url)
        return None
    profile = SUPPORT / "window"
    return subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run",
                             "--no-default-browser-check", "--disable-background-mode",
                             "--disable-features=msEdgeStartupBoost", "--window-size=1440,900"])


def message_box(text, title="Dante Visualizer"):
    if WINDOWS:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    else:
        print(text, file=sys.stderr)


def single_instance():
    """True if this is the only copy running. The Mac app warns never to run two copies."""
    if not WINDOWS:
        return True
    global _MUTEX
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _MUTEX = kernel32.CreateMutexW(None, False, "Local\\DanteVisualizerApp")   # held until we exit
    return ctypes.get_last_error() != 183      # ERROR_ALREADY_EXISTS


# ---------------------------------------------------------------- tray

class App:
    def __init__(self):
        self.settings = Settings()
        self.engine = Engine(self.settings)
        self.window = None
        self.icon = None
        self.quitting = threading.Event()

    def page_url(self):
        return self.engine.url + "?app=windows"

    def run(self):
        import pystray
        from PIL import Image

        try:
            image = Image.open(HERE / "app.ico")
        except Exception:
            image = Image.new("RGBA", (64, 64), (230, 40, 90, 255))
        self.icon = pystray.Icon("DanteVisualizer", image, "Dante Visualizer: starting…", self.menu(pystray))
        threading.Thread(target=self.boot, daemon=True, name="boot").start()
        self.icon.run()                         # the tray owns the main thread until Quit

    def menu(self, pystray):
        Item, Menu = pystray.MenuItem, pystray.Menu

        def ports():
            chosen = self.settings.get("interface")
            in_use = self.engine.interface_in_use()
            auto = "Automatic" + (f" (using {in_use})" if not chosen and in_use else "")
            items = [Item(auto, lambda: self.pick_port(None), checked=lambda _: not self.settings.get("interface"),
                          radio=True)]
            names = []
            for i in netif.all_ipv4():
                names.append(i["name"])
                label = " · ".join(dict.fromkeys([netif.daemon_name(i["name"]), i["name"], i["ip"]]))
                items.append(Item(label, (lambda n: lambda: self.pick_port(n))(i["name"]),
                                  checked=(lambda n: lambda _: self.settings.get("interface") == n)(i["name"]),
                                  radio=True))
            if chosen and chosen not in names:
                items.append(Item(f"{chosen}  ·  not connected", lambda: None, checked=lambda _: True, radio=True))
            return items

        return Menu(
            Item("Open Dante Visualizer", lambda: self.show_window(), default=True),
            Menu.SEPARATOR,
            Item("Live signal levels", lambda: self.toggle_metering(),
                 checked=lambda _: self.settings.get("metering", True)),
            Item("Network port", Menu(ports)),
            Menu.SEPARATOR,
            Item("Show logs", lambda: os.startfile(LOGS) if WINDOWS else None),
            Item("Quit", lambda: self.quit()),
        )

    def boot(self):
        try:
            ok = self.engine.start()
        except Exception:
            log(traceback.format_exc())
            ok, self.engine.error = False, "Dante Visualizer couldn't start. See launcher.log in the logs folder."
        if not ok:
            message_box(f"{self.engine.error}\n\nLogs: {LOGS}")
            self.quit()
            return
        try:
            (SUPPORT / "running.json").write_text(json.dumps({"port": self.engine.port}), encoding="utf-8")
        except OSError:
            pass
        self.update_title()
        self.show_window()
        threading.Thread(target=self.title_loop, daemon=True).start()

    def update_title(self):
        if self.icon:
            port = self.settings.get("interface") or self.engine.interface_in_use()
            self.icon.title = "Dante Visualizer" + (f" on {port}" if port else "")
            self.icon.update_menu()

    def title_loop(self):
        while not self.quitting.wait(5):
            self.update_title()

    def show_window(self):
        if self.engine.status != "Running":
            return
        if self.window and self.window.poll() is None:
            open_window(self.page_url())        # hands over to the open window's Edge, which shows it
            return
        self.window = open_window(self.page_url())
        if self.window:
            threading.Thread(target=self.watch_window, args=(self.window,), daemon=True).start()

    def watch_window(self, proc):
        proc.wait()
        if proc is self.window and not self.quitting.is_set():
            log("window closed; quitting")
            self.quit()

    def toggle_metering(self):
        threading.Thread(target=self.engine.set_metering, args=(not self.settings.get("metering", True),),
                         daemon=True).start()

    def pick_port(self, name):
        def switch():
            if self.icon:
                self.icon.title = "Dante Visualizer: switching port…"
            if not self.engine.switch_interface(name):
                message_box(f"{self.engine.error}\n\nLogs: {LOGS}")
            self.update_title()
            # The server's port can change: reopen the window on the new address.
            if self.window and self.window.poll() is None:
                old, self.window = self.window, None
                old.terminate()
            self.show_window()
        threading.Thread(target=switch, daemon=True).start()

    def quit(self):
        if self.quitting.is_set():
            return
        self.quitting.set()
        if self.icon:
            self.icon.title = "Dante Visualizer: stopping…"
        self.engine.stop()                      # devices get "stop metering" first
        if self.window and self.window.poll() is None:
            self.window.terminate()
        if self.icon:
            self.icon.stop()


def smoke():
    """CI check: start everything headless, load the page and the API, stop cleanly."""
    for d in (DATA, LOGS, MONITOR):
        d.mkdir(parents=True, exist_ok=True)
    settings = Settings()
    settings.data = {"metering": False}
    ports = netif.all_ipv4()
    if ports:
        # No Dante devices in CI: pin the first port so the netaudio daemon starts anyway.
        settings.data["interface"] = ports[0]["name"]
    print("ports:", ports, flush=True)
    engine = Engine(settings)
    ok = engine.start()
    print("server:", engine.url, "running" if ok else "FAILED", "| daemon mode:", engine.using_daemon, flush=True)
    try:
        answers = Engine.daemon_answers()
        print("netaudio daemon answers:", answers, flush=True)
        if ports and not answers:
            ok = False                  # a pinned port with an address must start the daemon
        for path in ("index.html", "app.js", "api/status", "api/workspace", "api/monitor/state"):
            with urllib.request.urlopen(engine.url + path, timeout=5) as r:
                print(path, r.status, len(r.read()), "bytes", flush=True)
    except Exception as e:
        print("request failed:", e, flush=True)
        ok = False
    t = time.time()
    engine.stop()
    print(f"stopped in {time.time() - t:.1f} s", flush=True)
    for name in ("server.log", "daemon.log", "meter.log"):
        p = LOGS / name
        if p.exists():
            print(f"--- {name}\n" + p.read_text(encoding="utf-8", errors="replace")[-3000:], flush=True)
    return 0 if ok else 1


def main():
    LOGS.mkdir(parents=True, exist_ok=True)
    if "--smoke" in sys.argv:
        return smoke()
    if not single_instance():
        # Already running: show its window instead of starting a second copy.
        try:
            port = json.loads((SUPPORT / "running.json").read_text(encoding="utf-8"))["port"]
            open_window(f"http://127.0.0.1:{port}/?app=windows")
        except Exception:
            message_box("Dante Visualizer is already running. Look for its icon by the clock.")
        return 0
    app = App()
    try:
        app.run()
    except Exception:
        log(traceback.format_exc())
        app.quit()
        message_box(f"Dante Visualizer stopped unexpectedly.\n\nLogs: {LOGS}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
