"""Run RockStar behind a Windows tray icon, with no console window.

The server is the same one ``scripts/run-local.ps1`` starts. It runs on a
thread of this process, and the tray icon shows that it is running:

    Open RockStar   opens the app in the browser (also a double-click)
    Open log        opens the log file
    Quit            stops the server cleanly, then ends the process
    Force quit      ends the process at once, with anything it started

Quit gives requests still running GRACEFUL_SHUTDOWN_S seconds, then cancels
them. If the server still has not stopped after QUIT_WAIT_S, the icon stays
and says so, and Force quit ends it. Either way the process ends for real:
work the server left running in the background (a preview backfill, a
conversion) does not keep it alive after the icon is gone.

If RockStar is already running on the port, the launcher only opens the
browser and exits, so a second click on the shortcut does no harm.

Start it with the venv's ``pythonw.exe`` (no console), or use the shortcut
that ``scripts/install-tray-shortcut.ps1`` creates:

    .venv\\Scripts\\pythonw.exe scripts\\rockstar_tray.py

Settings come from the same environment variables as run-local.ps1
(DLC_DIR, CONFIG_DIR, HOST, PORT, FEEDBACK_OFFLINE, DLC_BUILDER_DIR). A
shortcut cannot set those, so they can also go in a settings file,
``%USERPROFILE%\\FeedBackData\\rockstar.env``, one ``KEY=value`` per line
(``#`` starts a comment). A variable already set in the environment wins over
the file. ROCKSTAR_SETTINGS names a different file. The log goes to
LOG_FILE, by default ``%USERPROFILE%\\FeedBackData\\rockstar.log``.
"""

import asyncio
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ICON_PNG = REPO / "static" / "v3" / "brand" / "icon-192.png"
DEFAULT_DLC_BUILDER = Path(r"C:\Program Files\Rocksmith 2014 DLC Builder")
# uvicorn waits forever for running requests to finish unless it is given a
# limit; after this many seconds it cancels them and shuts the app down.
GRACEFUL_SHUTDOWN_S = 10
# How long Quit waits for the server, and then again after telling uvicorn to
# skip the rest of its shutdown, before it gives up and offers Force quit.
QUIT_WAIT_S = 20
FORCE_WAIT_S = 5


def read_settings_file(path):
    """``KEY=value`` lines from ``path`` as a dict; {} when the file is absent.

    Blank lines and lines starting with ``#`` are skipped, and one pair of
    surrounding quotes is taken off a value, so ``DLC_DIR="D:\\My Songs"``
    works as well as ``DLC_DIR=D:\\My Songs``.
    """
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    settings = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            settings[key] = value
    return settings


def settings_path(env=None, home=None):
    env = os.environ if env is None else env
    return Path(env.get("ROCKSTAR_SETTINGS") or Path(home or Path.home()) / "FeedBackData" / "rockstar.env")


def dlc_builder_tools(env=None):
    """DLC Builder's Tools folder (ww2ogg + revorb), from DLC_BUILDER_DIR."""
    env = os.environ if env is None else env
    return Path(env.get("DLC_BUILDER_DIR") or DEFAULT_DLC_BUILDER) / "Tools"


def apply_env_defaults(env=None, home=None):
    """Fill in every variable not already set: first from the settings file,
    then from the run-local.ps1 defaults."""
    env = os.environ if env is None else env
    for key, value in read_settings_file(settings_path(env, home)).items():
        env.setdefault(key, value)
    data_root = Path(home or Path.home()) / "FeedBackData"
    env.setdefault("DLC_DIR", str(data_root / "library"))
    env.setdefault("CONFIG_DIR", str(data_root / "config"))
    env.setdefault("HOST", "127.0.0.1")
    env.setdefault("PORT", "8000")
    env.setdefault("LOG_FILE", str(data_root / "rockstar.log"))
    # Offline by default: no outbound network calls (see lib/netpolicy.py).
    env.setdefault("FEEDBACK_OFFLINE", "1")
    if env["FEEDBACK_OFFLINE"].lower() in ("1", "true", "yes", "on"):
        env.setdefault("HF_HUB_OFFLINE", "1")
        env.setdefault("TRANSFORMERS_OFFLINE", "1")
    env.setdefault("PYTHONUTF8", "1")
    return env


def app_url(env=None):
    env = os.environ if env is None else env
    host = env.get("HOST", "127.0.0.1")
    if host in ("0.0.0.0", "::", ""):
        host = "localhost"
    return f"http://{host}:{env.get('PORT', '8000')}/"


def is_running(url, timeout=1.0):
    """True when a RockStar server already answers at ``url``."""
    try:
        with urllib.request.urlopen(url + "api/version", timeout=timeout) as resp:
            return resp.status == 200
    except OSError:
        return False


def _prepare_process():
    """Set up paths and output for running the server in this process."""
    for p in (REPO, REPO / "lib"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    os.environ["PYTHONPATH"] = os.pathsep.join(
        [str(REPO / "lib"), str(REPO)] + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else [])
    )
    # Decode .wem audio with DLC Builder's ww2ogg + revorb, as run-local.ps1 does.
    tools = dlc_builder_tools()
    if (tools / "ww2ogg.exe").exists():
        os.environ["PATH"] = str(tools) + os.pathsep + os.environ.get("PATH", "")
    for key in ("DLC_DIR", "CONFIG_DIR"):
        Path(os.environ[key]).mkdir(parents=True, exist_ok=True)
    Path(os.environ["LOG_FILE"]).parent.mkdir(parents=True, exist_ok=True)
    # pythonw.exe has no console, so sys.stdout / sys.stderr are None. Send
    # anything written to them to the log file instead of losing it (and
    # instead of the console logger failing on a missing stream).
    if sys.stdout is None or sys.stderr is None:
        stream = open(os.environ["LOG_FILE"], "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream
    os.chdir(REPO)


def _start_server():
    from logging_setup import configure_logging

    configure_logging()

    import uvicorn
    from main import server_options

    server = uvicorn.Server(
        uvicorn.Config("server:app", timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_S, **server_options())
    )
    stopped = threading.Event()
    threading.Thread(target=_serve, args=(server, stopped), name="rockstar-server", daemon=True).start()
    return server, stopped


def _serve(server, stopped):
    """Run ``server`` on this thread's own event loop; set ``stopped`` the
    moment it has shut down.

    Not ``server.run()``: that is ``asyncio.run``, which on the way out waits
    for every job in the loop's thread pool. A song-preview render or a
    conversion running there would hold Quit for as long as it takes.
    end_process deals with those threads instead.
    """
    factory = server.config.get_loop_factory()
    loop = factory() if factory else asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(server.serve())
    finally:
        stopped.set()


def _open_when_ready(server, stopped, url):
    for _ in range(600):  # up to 60 s for plugins to load
        if server.started:
            webbrowser.open(url)
            return
        if stopped.wait(0.1):
            return


def stop_server(server, stopped, wait=QUIT_WAIT_S, force_wait=FORCE_WAIT_S):
    """Ask the uvicorn ``server`` to stop; True once ``stopped`` is set.

    If it is still running after ``wait`` seconds, set ``force_exit`` (what a
    second Ctrl+C does: skip waiting for connections and the app's shutdown
    hooks) and wait ``force_wait`` more.
    """
    server.should_exit = True
    if not stopped.wait(wait):
        server.force_exit = True
        stopped.wait(force_wait)
    return stopped.is_set()


def stop_children(timeout=3.0, pid=None):
    """End every process this one (or ``pid``) started (ffmpeg, converters,
    a Demucs server), and their children: politely first, then by force."""
    try:
        import psutil
    except ImportError:
        return
    try:
        children = psutil.Process(pid).children(recursive=True)
    except psutil.Error:
        return
    for child in children:
        try:
            child.terminate()
        except psutil.Error:
            pass
    _, alive = psutil.wait_procs(children, timeout=timeout)
    for child in alive:
        try:
            child.kill()
        except psutil.Error:
            pass


def end_process(code=0, children_timeout=3.0):
    """End this process now, whatever threads are still running.

    A normal exit waits for every worker thread (thread pools are joined at
    exit), so a long background job would keep a "quit" RockStar running with
    no icon. Flush the log, stop child processes, and leave with os._exit.
    """
    import logging

    try:
        logging.shutdown()
    except Exception:
        pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass
    try:
        stop_children(children_timeout)
    finally:
        os._exit(code)


def main():
    apply_env_defaults()
    url = app_url()
    if is_running(url):
        webbrowser.open(url)
        return 0

    _prepare_process()
    import pystray
    from PIL import Image

    server, stopped = _start_server()
    log_file = os.environ["LOG_FILE"]

    def open_app(icon=None, item=None):
        webbrowser.open(url)

    def open_log(icon=None, item=None):
        if hasattr(os, "startfile"):
            os.startfile(log_file)
        else:
            webbrowser.open(Path(log_file).as_uri())

    quitting = threading.Lock()

    def _quit(icon):
        icon.title = "RockStar: stopping…"
        if stop_server(server, stopped):
            icon.stop()  # main() then ends the process
            return
        icon.title = "RockStar: did not stop. Use Force quit."
        icon.notify("RockStar did not stop. Choose Force quit to end it.", "RockStar")
        quitting.release()  # let Quit be tried again

    def quit_app(icon, item=None):
        # Menu actions run on the tray's own thread; waiting there would
        # freeze the menu, and with it Force quit.
        if quitting.acquire(blocking=False):
            threading.Thread(target=_quit, args=(icon,), name="rockstar-quit", daemon=True).start()

    def force_quit(icon, item=None):
        server.should_exit = server.force_exit = True
        try:
            icon.visible = False  # take the icon away now, not at next hover
        finally:
            end_process(1, children_timeout=1.0)

    icon = pystray.Icon(
        "RockStar",
        Image.open(ICON_PNG),
        f"RockStar: running at {url}",
        menu=pystray.Menu(
            pystray.MenuItem("Open RockStar", open_app, default=True),
            pystray.MenuItem("Open log", open_log),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", quit_app),
            pystray.MenuItem("Force quit", force_quit),
        ),
    )

    def watch(icon):
        icon.visible = True
        _open_when_ready(server, stopped, url)
        stopped.wait()
        # The server stopped without Quit (for example the port was taken):
        # say so and take the icon away rather than show a dead app as running.
        if not server.should_exit:
            try:
                icon.notify("RockStar stopped. Open the log to see why.", "RockStar")
                time.sleep(5)
            finally:
                icon.stop()

    icon.run(setup=watch)
    end_process(0)


if __name__ == "__main__":
    sys.exit(main())
