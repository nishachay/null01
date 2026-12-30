#!/usr/bin/env python3
"""
Null 01 — Native Linux Desktop App (GTK 3 + WebKit2 + System Tray).

Ships like a real hardware companion app:
- Own native window (no Chrome/browser, no address bar, no tabs)
- Own system tray icon (stays alive in the background when closed)
- Launches the BLE + AI engine internally (or attaches if already running)
"""
from __future__ import annotations

import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
ICON_PATH = os.path.join(ROOT, "packaging", "null01.svg")
URL = "http://127.0.0.1:8765/app"
STATE_URL = "http://127.0.0.1:8765/api/state"
CFG_URL = "http://127.0.0.1:8765/api/config"
CENTER_URL = "http://127.0.0.1:8765/api/center"

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, GLib, Gtk, WebKit2  # noqa: E402

try:
    gi.require_version("AppIndicator3", "0.1")
    from gi.repository import AppIndicator3  # noqa: E402

    HAS_TRAY = True
except Exception:
    HAS_TRAY = False


def port_open(host: str = "127.0.0.1", port: int = 8765) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def http_post_json(url: str, body: dict | None = None) -> None:
    def _send() -> None:
        try:
            data = json.dumps(body or {}).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=1.5):
                pass
        except Exception:
            pass

    threading.Thread(target=_send, daemon=True).start()


def http_get_json(url: str) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=0.8) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


from daemon.paths import runtime_dir

FOCUS_FLAG_PATH = os.path.join(runtime_dir(), "main_focused")


def _set_focus_flag(focused: bool) -> None:
    try:
        if focused:
            with open(FOCUS_FLAG_PATH, "w", encoding="utf-8") as fp:
                fp.write(str(os.getpid()))
        elif os.path.exists(FOCUS_FLAG_PATH):
            os.remove(FOCUS_FLAG_PATH)
    except OSError:
        pass


class Null01App:
    def __init__(self, start_hidden: bool = False) -> None:
        self.engine_proc: subprocess.Popen | None = None
        self.hud_proc: subprocess.Popen | None = None
        self.hud_enabled = True
        self.owns_engine = False
        self.os_mouse_on = False
        self._was_connected = False
        self._quitting = False
        self._updating_menu = False

        # Start local engine only if not already running (window opens immediately, loads once ready)
        if not port_open():
            run_sh = os.path.join(ROOT, "run.sh")
            if os.path.exists(run_sh):
                self.engine_proc = subprocess.Popen(
                    [run_sh, "--no-browser"],
                    cwd=ROOT,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                self.owns_engine = True

        # Native GTK Window (no URL bar, no tabs, matte dark frame)
        # Set app ID / WM_CLASS so GNOME Wayland dock & overview show "Null 01" + custom icon (never desktop_app.py!)
        GLib.set_prgname("null01")
        GLib.set_application_name("Null 01")
        Gtk.Window.set_default_icon_name("null01")
        self.win = Gtk.Window(title="Null 01")
        self.win.set_icon_name("null01")
        self.win.set_default_size(1120, 700)
        self.win.set_size_request(820, 560)
        self.win.set_position(Gtk.WindowPosition.CENTER)
        if os.path.exists(ICON_PATH):
            try:
                self.win.set_icon_from_file(ICON_PATH)
            except Exception:
                pass

        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.set_property("gtk-application-prefer-dark-theme", True)

        # WebKit2 view (local companion surface only)
        wk_settings = WebKit2.Settings()
        wk_settings.set_enable_javascript(True)
        wk_settings.set_enable_webgl(True)
        wk_settings.set_enable_developer_extras(False)
        wk_settings.set_enable_smooth_scrolling(True)

        WebKit2.WebContext.get_default().set_cache_model(WebKit2.CacheModel.DOCUMENT_VIEWER)
        self.view = WebKit2.WebView.new_with_settings(wk_settings)
        bg = Gdk.RGBA()
        bg.parse("#0b0b0c")
        self.view.set_background_color(bg)
        self.view.connect("context-menu", lambda *_: True)  # clean native feel
        self._app_loaded = False
        self._wait_ticks = 0
        self.view.connect("load-failed", self._on_load_failed)
        if port_open():
            self._app_loaded = True
            self.view.load_uri(URL)
        else:
            self.view.load_html(
                "<!doctype html><html><body style='margin:0;height:100vh;display:flex;"
                "align-items:center;justify-content:center;background:#0b0b0c;color:#9a9aa2;"
                "font:500 14px system-ui,-apple-system,sans-serif;'>Starting Null 01…</body></html>",
                None,
            )
            GLib.timeout_add(150, self._wait_for_server)

        self.win.add(self.view)
        self.win.connect("delete-event", self._on_delete)
        self.win.connect("notify::is-active", self._on_focus_changed)
        self.win.connect("hide", lambda *_: _set_focus_flag(False))

        # System Tray Indicator (keeps ring active when window closes)
        self.indicator = None
        self.active_item = None
        self.status_item = None
        if HAS_TRAY:
            self._build_tray()

        GLib.timeout_add(1500, self._poll_state)

        if not start_hidden:
            self.win.show_all()

        self._sync_hud()

    def _sync_hud(self) -> None:
        hud_py = os.path.join(ROOT, "hud_overlay.py")
        if self.hud_enabled and os.path.exists(hud_py):
            if self.hud_proc is None or self.hud_proc.poll() is not None:
                env = os.environ.copy()
                env["GDK_BACKEND"] = "x11"
                self.hud_proc = subprocess.Popen(
                    [sys.executable, hud_py],
                    cwd=ROOT,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        elif self.hud_proc is not None and self.hud_proc.poll() is None:
            self.hud_proc.terminate()
            self.hud_proc = None

    def _wait_for_server(self) -> bool:
        if self._quitting or self._app_loaded:
            return False
        self._wait_ticks += 1
        if port_open():
            self._app_loaded = True
            self.view.load_uri(URL)
            return False
        if self._wait_ticks == 80:  # ~12 s without response
            self.view.load_html(
                "<!doctype html><html><body style='margin:0;height:100vh;display:flex;"
                "flex-direction:column;gap:8px;align-items:center;justify-content:center;"
                "background:#0b0b0c;color:#e5e5e8;font:500 14px system-ui,-apple-system,sans-serif;'>"
                "<div>Could not start the Null 01 engine.</div>"
                "<div style='color:#9a9aa2;font-weight:400;'>Still retrying… check that /dev/uinput and Python deps are installed.</div>"
                "</body></html>",
                None,
            )
        return True

    def _on_load_failed(self, _view, _event, failing_uri, _err) -> bool:
        if self._quitting or not failing_uri or not str(failing_uri).startswith(URL):
            return False
        self._app_loaded = False
        GLib.timeout_add(300, self._wait_for_server)
        return True

    def _build_tray(self) -> None:
        self.indicator = AppIndicator3.Indicator.new(
            "null01",
            ICON_PATH if os.path.exists(ICON_PATH) else "input-mouse-symbolic",
            AppIndicator3.IndicatorCategory.HARDWARE,
        )
        self.indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
        self.indicator.set_title("Null 01")

        menu = Gtk.Menu()

        self.status_item = Gtk.MenuItem(label="Searching for ring…")
        self.status_item.set_sensitive(False)
        menu.append(self.status_item)

        menu.append(Gtk.SeparatorMenuItem())

        open_item = Gtk.MenuItem(label="Open Null 01")
        open_item.connect("activate", lambda *_: self.show_window())
        menu.append(open_item)

        self.active_item = Gtk.CheckMenuItem(label="Active")
        self.active_item.connect("toggled", self._on_tray_active_toggled)
        menu.append(self.active_item)

        self.hud_item = Gtk.CheckMenuItem(label="Mini HUD")
        self.hud_item.set_active(True)
        self.hud_item.connect("toggled", self._on_tray_hud_toggled)
        menu.append(self.hud_item)

        center_item = Gtk.MenuItem(label="Recenter")
        center_item.connect("activate", lambda *_: http_post_json(CENTER_URL, {}))
        menu.append(center_item)

        menu.append(Gtk.SeparatorMenuItem())

        quit_item = Gtk.MenuItem(label="Quit (stops ring)")
        quit_item.connect("activate", lambda *_: self.quit())
        menu.append(quit_item)

        menu.show_all()
        self.indicator.set_menu(menu)

    def _on_tray_active_toggled(self, item: Gtk.CheckMenuItem) -> None:
        if self._updating_menu:
            return
        want = bool(item.get_active())
        self.os_mouse_on = want
        http_post_json(CFG_URL, {"stage": 3, "os_mouse": want})

    def _on_tray_hud_toggled(self, item: Gtk.CheckMenuItem) -> None:
        self.hud_enabled = bool(item.get_active())
        self._sync_hud()

    def _poll_state(self) -> bool:
        if self._quitting:
            return False

        def _fetch() -> None:
            st = http_get_json(STATE_URL)
            if not st:
                return
            tel = st.get("telemetry") or {}
            cfg = st.get("cfg") or {}
            conn = bool(tel.get("connected"))
            bat = tel.get("battery_pct")
            on = bool(cfg.get("os_mouse"))

            def _apply() -> bool:
                prev_conn = self._was_connected
                self._was_connected = conn
                self.os_mouse_on = on
                if conn and not prev_conn:
                    msg = f"Connected · {bat}%" if bat is not None else "Connected"
                    try:
                        subprocess.Popen(
                            ["notify-send", "-a", "Null 01", "-i", ICON_PATH if os.path.exists(ICON_PATH) else "input-mouse", "Null 01", msg],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                    except Exception:
                        pass
                if self.status_item is not None:
                    if conn:
                        txt = f"Connected · {bat}%" if bat is not None else "Connected"
                    else:
                        txt = "Searching for ring…"
                    self.status_item.set_label(txt)
                if self.active_item is not None and self.active_item.get_active() != on:
                    self._updating_menu = True
                    self.active_item.set_active(on)
                    self._updating_menu = False
                return False

            GLib.idle_add(_apply)

        threading.Thread(target=_fetch, daemon=True).start()
        return True

    def show_window(self) -> None:
        self.win.show_all()
        self.win.present()

    def _on_focus_changed(self, *_args) -> None:
        _set_focus_flag(bool(self.win.is_active() and self.win.get_visible()))

    def _on_delete(self, *_args) -> bool:
        _set_focus_flag(False)
        # Real companion app behavior: hide to system tray instead of killing the ring
        if HAS_TRAY and not self._quitting:
            self.win.hide()
            return True
        self.quit()
        return False

    def quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        _set_focus_flag(False)
        if self.hud_proc is not None and self.hud_proc.poll() is None:
            try:
                self.hud_proc.terminate()
            except Exception:
                pass
        if self.owns_engine and self.engine_proc is not None:
            try:
                os.killpg(os.getpgid(self.engine_proc.pid), signal.SIGTERM)
            except Exception:
                try:
                    self.engine_proc.terminate()
                except Exception:
                    pass
        Gtk.main_quit()


def _acquire_single_instance(lock_path: str | None = None):
    lock_path = lock_path or os.path.join(runtime_dir(), "app.lock")
    fp = open(lock_path, "w")
    try:
        fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fp.close()
        return None
    fp.write(str(os.getpid()))
    fp.flush()
    return fp


def main() -> None:
    lock_fp = _acquire_single_instance()
    if lock_fp is None:
        print("Null 01 is already running.", file=sys.stderr)
        return
    start_hidden = "--tray" in sys.argv or "--minimized" in sys.argv
    app = Null01App(start_hidden=start_hidden)
    signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(app.quit))
    signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(app.quit))
    try:
        Gtk.main()
    finally:
        lock_fp.close()


if __name__ == "__main__":
    main()
