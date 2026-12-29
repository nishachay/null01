#!/usr/bin/env python3
"""
Null 01 — Floating click-through Mini HUD pill (Cairo + GTK3/XWayland).

Always-on-top across every app & workspace:
  - Idle aim/scroll mode: compact 180×40 anodized matte pill (round status dot + mini-map + mode)
  - Voice capturing mode: expands cleanly to 252×44 pill with pulsing recording dot,
    8 live mic waveform bars driven from microphone RMS, and jitter-free elapsed timer
  - Transcribing / Pasted / Copied / Error states: calm instant confirmation (204×40 for error)
  - Streams live telemetry over SSE (/api/stream) with automatic reconnect
  - Single-instance lock so duplicate pills can never stack
"""
from __future__ import annotations

import fcntl
import json
import math
import os
import signal
import sys
import threading
import time
import urllib.request

# Force X11/XWayland so GTK can position bottom-right + stay always-on-top on GNOME Wayland
os.environ.setdefault("GDK_BACKEND", "x11")

import cairo  # noqa: E402
import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from daemon.paths import runtime_dir

STREAM_URL = "http://127.0.0.1:8765/api/stream"
FOCUS_FLAG_PATH = os.path.join(runtime_dir(), "main_focused")
HUD_W_COMPACT, HUD_H_COMPACT = 180, 40
HUD_W_VOICE, HUD_H_VOICE = 252, 44
HUD_W_ERR, HUD_H_ERR = 204, 40


def _short_voice_error(err: str) -> str:
    low = (err or "").lower()
    if "key" in low:
        return "Add key"
    if "speech" in low or "nothing" in low:
        return "No speech"
    if "mic" in low:
        return "Mic error"
    if "clip" in low:
        return "Clipboard error"
    return "Voice error"


class MiniHud(Gtk.Window):
    def __init__(self) -> None:
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.set_title("Null 01 HUD")
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_accept_focus(False)
        self.set_focus_on_map(False)
        self.set_keep_above(True)
        self.stick()
        self.set_type_hint(Gdk.WindowTypeHint.DOCK)
        self.set_app_paintable(True)
        self.set_default_size(HUD_W_COMPACT, HUD_H_COMPACT)

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None and screen.is_composited():
            self.set_visual(visual)

        self.area = Gtk.DrawingArea()
        self.area.set_size_request(HUD_W_COMPACT, HUD_H_COMPACT)
        self.area.connect("draw", self._on_draw)
        self.add(self.area)

        self.connect("realize", self._on_realize)
        self.connect("destroy", Gtk.main_quit)

        self._cur_w = HUD_W_COMPACT
        self._cur_h = HUD_H_COMPACT

        # Shared telemetry snapshot
        self.conn = False
        self.os_mouse = False
        self.sim_x = 0.5
        self.sim_y = 0.5
        self.handshake = False
        self.scroll_mode = False
        self.scroll_tilt = 0.0
        self.ac_progress = 0.0
        self.last_event: str | None = None
        self._seeded_event = False
        self.flash_label = ""
        self.flash_until = 0.0

        # Live Null 01 Voice state
        self.voice_state = "idle"
        self.voice_elapsed = 0.0
        self.voice_levels = [0.0] * 8
        self.voice_error = ""

        self._running = True
        self._place_corner(HUD_W_COMPACT, HUD_H_COMPACT)
        self.show_all()
        threading.Thread(target=self._sse_loop, daemon=True).start()
        GLib.timeout_add(33, self._tick)  # ~30 fps silky waveform & mini-map

    def _on_realize(self, *_args) -> None:
        gdk_win = self.get_window()
        if gdk_win is not None:
            empty_region = cairo.Region()
            gdk_win.input_shape_combine_region(empty_region, 0, 0)
            gdk_win.set_pass_through(True)

    def _place_corner(self, w: int, h: int) -> None:
        disp = Gdk.Display.get_default()
        if disp is None:
            return
        mon = disp.get_primary_monitor() or disp.get_monitor(0)
        if mon is None:
            return
        geo = mon.get_geometry()
        self.move(geo.x + geo.width - w - 22, geo.y + geo.height - h - 26)

    def _resize_pill(self, w: int, h: int) -> None:
        if w == self._cur_w and h == self._cur_h:
            return
        self._cur_w = w
        self._cur_h = h
        self.area.set_size_request(w, h)
        self.resize(w, h)
        self._place_corner(w, h)

    def _apply_telemetry(self, t: dict) -> None:
        cfg = t.get("cfg") or {}
        it = t.get("intent") or {}
        ac = t.get("auto_center") or {}
        v = t.get("voice") or {}

        self.conn = bool(t.get("connected"))
        self.os_mouse = bool(cfg.get("os_mouse"))
        self.sim_x = max(0.0, min(1.0, float(t.get("sim_x", 0.5))))
        self.sim_y = max(0.0, min(1.0, float(t.get("sim_y", 0.5))))
        self.handshake = bool(it.get("handshake_mode"))
        self.scroll_mode = bool(it.get("scroll_mode"))
        self.scroll_tilt = float(it.get("scroll_tilt_deg", 0.0))
        self.ac_progress = max(0.0, min(1.0, float(ac.get("progress", 0.0))))

        self.voice_state = str(v.get("state", "idle"))
        self.voice_elapsed = float(v.get("elapsed_s", 0.0))
        lvls = v.get("levels")
        if isinstance(lvls, list) and len(lvls) >= 8:
            self.voice_levels = [max(0.0, min(1.0, float(x))) for x in lvls[-8:]]
        self.voice_error = str(v.get("last_error", ""))

        ev = it.get("last_event")
        if not self._seeded_event:
            self._seeded_event = True
            self.last_event = ev
        elif ev and ev != self.last_event:
            self.last_event = ev
            if ev in ("left_click", "right_click", "press_enter", "voice_cancel"):
                self.flash_label = {
                    "left_click": "Click",
                    "right_click": "Right-click",
                    "press_enter": "Enter",
                    "voice_cancel": "Cancelled",
                }[ev]
                self.flash_until = time.monotonic() + (1.0 if ev == "voice_cancel" else 0.65)

    def _sse_loop(self) -> None:
        while self._running:
            try:
                req = urllib.request.Request(STREAM_URL, headers={"Accept": "text/event-stream"})
                with urllib.request.urlopen(req, timeout=5.0) as resp:
                    for raw_line in resp:
                        if not self._running:
                            break
                        if raw_line.startswith(b"data:"):
                            payload = raw_line[5:].strip()
                            if payload:
                                self._apply_telemetry(json.loads(payload.decode("utf-8")))
            except Exception:
                self.conn = False
                self.voice_state = "idle"
                self.voice_levels = [0.0] * 8
                time.sleep(0.6)

    @staticmethod
    def _main_app_focused() -> bool:
        try:
            with open(FOCUS_FLAG_PATH, "r", encoding="utf-8") as fp:
                pid = int(fp.read().strip())
            os.kill(pid, 0)
            return True
        except (OSError, ValueError):
            return False

    def _tick(self) -> bool:
        if not self._running:
            return False
        voice_visible = self.voice_state != "idle"
        want_show = (voice_visible or self.conn) and not self._main_app_focused()

        if self.voice_state == "listening":
            self._resize_pill(HUD_W_VOICE, HUD_H_VOICE)
        elif self.voice_state == "error":
            self._resize_pill(HUD_W_ERR, HUD_H_ERR)
        else:
            self._resize_pill(HUD_W_COMPACT, HUD_H_COMPACT)

        if want_show and not self.get_visible():
            self._place_corner(self._cur_w, self._cur_h)
            self.show_all()
        elif not want_show and self.get_visible():
            self.hide()
        if self.get_visible():
            self.area.queue_draw()
        return True

    @staticmethod
    def _round_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()

    @staticmethod
    def _draw_anodized_card(
        cr: cairo.Context, w: float, h: float, r: float = 12.0, border_rgb: tuple[float, float, float, float] | None = None
    ) -> None:
        # Matches --anod-bg (#1b1b1e -> #121215) and packaging/null01.svg quiet top-lit rim
        MiniHud._round_rect(cr, 1, 1, w - 2, h - 2, r)
        grad = cairo.LinearGradient(0, 1, 0, h - 1)
        grad.add_color_stop_rgba(0.0, 0.106, 0.106, 0.118, 0.96)
        grad.add_color_stop_rgba(1.0, 0.071, 0.071, 0.082, 0.96)
        cr.set_source(grad)
        cr.fill_preserve()
        cr.set_line_width(1.0)
        if border_rgb is not None:
            cr.set_source_rgba(*border_rgb)
            cr.stroke()
        else:
            # Soft directional rim (0.09 top / 0.07 side / 0.05 bottom) matching app/tokens.css
            rim = cairo.LinearGradient(0, 1, 0, h - 1)
            rim.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.09)
            rim.add_color_stop_rgba(0.5, 1.0, 1.0, 1.0, 0.07)
            rim.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.05)
            cr.set_source(rim)
            cr.stroke()

    @staticmethod
    def _cap_baseline(cr: cairo.Context, h: float) -> float:
        # Lock baseline to cap-height so descenders ("Listening", "Pasted") never jump vertically
        cap_h = cr.text_extents("H").height
        return h / 2.0 + cap_h / 2.0

    @staticmethod
    def _draw_dot(cr: cairo.Context, cx: float, cy: float, radius: float, rgba: tuple[float, float, float, float]) -> None:
        cr.arc(cx, cy, radius, 0, math.tau)
        cr.set_source_rgba(*rgba)
        cr.fill()

    def _draw_voice_listening(self, cr: cairo.Context, w: float, h: float, now: float) -> None:
        pulse = 0.5 + 0.5 * math.sin(now * 6.0)
        self._draw_anodized_card(cr, w, h, 12.0, (1.0, 0.27, 0.23, 0.34 + 0.16 * pulse))

        # Unified round hardware status dot
        self._draw_dot(cr, 18.0, h / 2.0, 3.2, (1.0, 0.27, 0.23, 0.78 + 0.22 * pulse))

        # Sentence-case Geist label (fixed cap-height baseline)
        cr.select_font_face("Geist", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(12.0)
        cr.set_source_rgba(0.961, 0.961, 0.969, 0.96)
        cr.move_to(30, self._cap_baseline(cr, h))
        cr.show_text("Listening")

        # 8 rounded vertical bars driven by real live mic RMS
        bx0 = 112
        bw = 4.5
        gap = 3.5
        max_bh = 20.0
        min_bh = 4.0
        for i in range(8):
            lvl = self.voice_levels[i] if i < len(self.voice_levels) else 0.0
            bh = min_bh + (max_bh - min_bh) * lvl
            bx = bx0 + i * (bw + gap)
            by = h / 2 - bh / 2
            self._round_rect(cr, bx, by, bw, bh, 2.25)
            if lvl > 0.18:
                cr.set_source_rgba(1.0, 0.27, 0.23, 0.95)
            else:
                cr.set_source_rgba(0.961, 0.961, 0.969, 0.22)
            cr.fill()

        # Jitter-free tabular elapsed timer drawn right-to-left on fixed digit slots
        secs = int(max(0.0, self.voice_elapsed))
        t_txt = f"{secs // 60}:{secs % 60:02d}"
        cr.select_font_face("Geist", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(12.0)
        cr.set_source_rgba(0.576, 0.576, 0.604, 0.96)  # --muted #93939a (5.38:1+ AA)
        digit_w = max(cr.text_extents(ch).x_advance for ch in "0123456789")
        colon_w = cr.text_extents(":").x_advance
        by = self._cap_baseline(cr, h)
        cursor_x = w - 14.0
        for ch in reversed(t_txt):
            slot_w = colon_w if ch == ":" else digit_w
            adv = cr.text_extents(ch).x_advance
            cursor_x -= slot_w
            cr.move_to(cursor_x + (slot_w - adv) / 2.0, by)
            cr.show_text(ch)

    def _on_draw(self, _widget: Gtk.Widget, cr: cairo.Context) -> bool:
        w, h = float(self._cur_w), float(self._cur_h)
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        now = time.monotonic()

        # Active live mic waveform card
        if self.voice_state == "listening":
            self._draw_voice_listening(cr, w, h, now)
            return False

        # Base anodized matte pill (matches Null icon + companion app controls)
        self._draw_anodized_card(cr, w, h, 12.0)

        # Voice transient states (thinking / pasted / copied / error)
        if self.voice_state in ("transcribing", "pasted", "copied", "error"):
            if self.voice_state == "transcribing":
                pulse = 0.5 + 0.5 * math.sin(now * 8.0)
                dot_col = (0.961, 0.961, 0.969, 0.50 + 0.50 * pulse)
                label = "Thinking…"
            elif self.voice_state == "pasted":
                dot_col = (0.188, 0.820, 0.345, 1.0)
                label = "Pasted"
            elif self.voice_state == "copied":
                dot_col = (0.188, 0.820, 0.345, 1.0)
                label = "Copied"
            else:
                dot_col = (0.961, 0.725, 0.259, 1.0)
                label = _short_voice_error(self.voice_error)

            self._draw_dot(cr, 18.0, h / 2.0, 3.2, dot_col)
            cr.select_font_face("Geist", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(12.0)
            cr.set_source_rgba(0.961, 0.961, 0.969, 0.96)
            cr.move_to(32, self._cap_baseline(cr, h))
            cr.show_text(label)
            return False

        # Normal aim / paused / scroll / click mini-map card
        flashing = now < self.flash_until and bool(self.flash_label)
        dim_rgb = (0.529, 0.529, 0.561, 1.0)  # --dim #87878f (4.61:1+ AA)
        if flashing:
            label = self.flash_label
            dot_col = (0.188, 0.820, 0.345, 1.0)
        elif not self.os_mouse:
            label = "Paused"
            dot_col = dim_rgb
        elif self.handshake:
            if not self.scroll_mode:
                label = "Right-click"
                dot_col = (0.961, 0.961, 0.969, 0.92)
            elif self.scroll_tilt >= 8.0:
                label = "Scroll up"
                dot_col = (0.961, 0.725, 0.259, 1.0)
            elif self.scroll_tilt <= -8.0:
                label = "Scroll down"
                dot_col = (0.961, 0.725, 0.259, 1.0)
            else:
                label = "Scroll"
                dot_col = (0.961, 0.725, 0.259, 1.0)
        else:
            label = "Aim"
            dot_col = (0.188, 0.820, 0.345, 1.0) if self.conn else dim_rgb

        # Unified round status dot
        self._draw_dot(cr, 15.0, h / 2.0, 3.0, dot_col)

        # Concentric mini-map track (outer r=12 - 7px inset = inner r=5!)
        mx, my, mw, mh = 26, 7, 46, 26
        self._round_rect(cr, mx, my, mw, mh, 5.0)
        cr.set_source_rgba(0.051, 0.051, 0.059, 0.92)  # --surface-sunk #0d0d0f
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.08)
        cr.set_line_width(0.8)
        cr.stroke()

        cr.set_source_rgba(1, 1, 1, 0.09)
        cr.set_line_width(0.6)
        cr.move_to(mx + mw / 2, my + 3)
        cr.line_to(mx + mw / 2, my + mh - 3)
        cr.move_to(mx + 3, my + mh / 2)
        cr.line_to(mx + mw - 3, my + mh / 2)
        cr.stroke()

        cx = mx + 4 + self.sim_x * (mw - 8)
        cy = my + 4 + self.sim_y * (mh - 8)
        if self.ac_progress > 0.04:
            cr.arc(cx, cy, 4.8, -math.pi / 2, -math.pi / 2 + math.tau * self.ac_progress)
            cr.set_source_rgba(0.961, 0.961, 0.969, 0.72)
            cr.set_line_width(1.2)
            cr.stroke()
        self._draw_dot(cr, cx, cy, 2.3, dot_col)

        cr.select_font_face("Geist", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(12.0)
        cr.set_source_rgba(0.961, 0.961, 0.969, 0.96 if (flashing or self.handshake) else 0.88)
        cr.move_to(82, self._cap_baseline(cr, h))
        cr.show_text(label)
        return False

    def stop(self) -> None:
        self._running = False
        Gtk.main_quit()


def _acquire_single_instance(lock_path: str | None = None):
    lock_path = lock_path or os.path.join(runtime_dir(), "hud.lock")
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
        print("Null 01 HUD is already running.", file=sys.stderr)
        return
    hud = MiniHud()
    signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(hud.stop))
    signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(hud.stop))
    try:
        Gtk.main()
    finally:
        lock_fp.close()


if __name__ == "__main__":
    main()
