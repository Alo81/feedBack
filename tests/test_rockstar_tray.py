"""Tests for the pure parts of the Windows tray launcher (scripts/rockstar_tray.py)."""

import importlib.util
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("rockstar_tray", REPO / "scripts" / "rockstar_tray.py")
tray = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tray)


def test_env_defaults_match_run_local(tmp_path):
    env = tray.apply_env_defaults({}, home=tmp_path)
    data = tmp_path / "FeedBackData"
    assert env["DLC_DIR"] == str(data / "library")
    assert env["CONFIG_DIR"] == str(data / "config")
    assert env["HOST"] == "127.0.0.1"
    assert env["PORT"] == "8000"
    assert env["LOG_FILE"] == str(data / "rockstar.log")
    assert env["FEEDBACK_OFFLINE"] == "1"
    assert env["HF_HUB_OFFLINE"] == "1"


def test_env_defaults_keep_values_already_set(tmp_path):
    env = tray.apply_env_defaults({"PORT": "8080", "DLC_DIR": "D:/Songs", "FEEDBACK_OFFLINE": "0"}, home=tmp_path)
    assert env["PORT"] == "8080"
    assert env["DLC_DIR"] == "D:/Songs"
    assert "HF_HUB_OFFLINE" not in env


def test_settings_file_fills_unset_variables(tmp_path):
    data = tmp_path / "FeedBackData"
    data.mkdir()
    (data / "rockstar.env").write_text(
        "# my settings\n"
        "\n"
        'DLC_DIR="F:\\My Songs\\sloppak"\n'
        "FEEDBACK_OFFLINE = 0\n"
        "DLC_BUILDER_DIR='F:\\DLC Builder'\n"
        "not a setting\n",
        encoding="utf-8",
    )
    env = tray.apply_env_defaults({}, home=tmp_path)
    assert env["DLC_DIR"] == "F:\\My Songs\\sloppak"
    assert env["FEEDBACK_OFFLINE"] == "0"
    assert env["DLC_BUILDER_DIR"] == "F:\\DLC Builder"
    assert "HF_HUB_OFFLINE" not in env  # online, from the file
    assert env["CONFIG_DIR"] == str(data / "config")  # untouched default
    assert "not a setting" not in env


def test_environment_wins_over_settings_file(tmp_path):
    data = tmp_path / "FeedBackData"
    data.mkdir()
    (data / "rockstar.env").write_text("PORT=9000\nDLC_DIR=D:/FromFile\n", encoding="utf-8")
    env = tray.apply_env_defaults({"PORT": "8080"}, home=tmp_path)
    assert env["PORT"] == "8080"
    assert env["DLC_DIR"] == "D:/FromFile"


def test_rockstar_settings_names_another_file(tmp_path):
    other = tmp_path / "elsewhere.env"
    other.write_text("PORT=8123\n", encoding="utf-8")
    env = tray.apply_env_defaults({"ROCKSTAR_SETTINGS": str(other)}, home=tmp_path)
    assert env["PORT"] == "8123"


def test_settings_file_tolerates_utf8_bom(tmp_path):
    path = tmp_path / "s.env"
    path.write_text("PORT=8001\n", encoding="utf-8-sig")
    assert tray.read_settings_file(path) == {"PORT": "8001"}


def test_dlc_builder_tools_follows_dlc_builder_dir():
    assert tray.dlc_builder_tools({"DLC_BUILDER_DIR": "F:/DLC Builder"}) == Path("F:/DLC Builder/Tools")
    assert tray.dlc_builder_tools({}) == tray.DEFAULT_DLC_BUILDER / "Tools"


def test_app_url_uses_localhost_for_wildcard_host():
    assert tray.app_url({"HOST": "0.0.0.0", "PORT": "8080"}) == "http://localhost:8080/"
    assert tray.app_url({"HOST": "127.0.0.1", "PORT": "8000"}) == "http://127.0.0.1:8000/"


def test_is_running_checks_the_version_endpoint():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/api/version" else 404)
            self.end_headers()

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        assert tray.is_running(f"http://127.0.0.1:{port}/")
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert not tray.is_running(f"http://127.0.0.1:{port}/", timeout=0.2)


class _FakeServer:
    """Stands in for uvicorn.Server: its thread ends once the flag it waits on is set."""

    def __init__(self, stops_on):
        self.should_exit = False
        self.force_exit = False
        self._stops_on = stops_on
        self.stopped = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while self._stops_on is None or not getattr(self, self._stops_on):
            time.sleep(0.01)
        self.stopped.set()


def test_stop_server_returns_once_the_server_stops():
    server = _FakeServer("should_exit")
    assert tray.stop_server(server, server.stopped, wait=2, force_wait=2)
    assert not server.force_exit  # stopped in time, no forcing needed


def test_stop_server_forces_a_server_that_lingers():
    server = _FakeServer("force_exit")
    assert tray.stop_server(server, server.stopped, wait=0.1, force_wait=2)
    assert server.force_exit


def test_stop_server_reports_a_server_that_will_not_stop():
    server = _FakeServer(None)
    assert not tray.stop_server(server, server.stopped, wait=0.05, force_wait=0.05)


def test_stop_children_ends_the_whole_tree():
    import subprocess
    import sys

    import psutil

    # A parent that starts a grandchild, as the server starts ffmpeg; stopping
    # the parent's children must reach the grandchild too.
    code = (
        "import subprocess, sys, time;"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
        "time.sleep(60)"
    )
    parent = subprocess.Popen([sys.executable, "-c", code])
    try:
        deadline = time.time() + 10
        while not psutil.Process(parent.pid).children() and time.time() < deadline:
            time.sleep(0.05)
        tree = psutil.Process(parent.pid).children(recursive=True)
        assert tree
        tray.stop_children(timeout=5, pid=parent.pid)
        _, alive = psutil.wait_procs(tree, timeout=5)
        assert not alive
    finally:
        parent.kill()
