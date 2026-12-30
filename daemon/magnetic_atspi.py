"""
Ubuntu AT-SPI2 Magnetic UI Snapping & Sticky Semantic Targets for Null 01.

Turns tiny ~16 px buttons, tabs, and links into gentle gravity wells + subtle
"honey friction" damping ONLY when the cursor slows down to land (zero pull
during fast sweeps, fails soft to 1.0x when targets == 0).

Architecture:
  - Background daemon thread caches clickable AT-SPI2 bounding boxes as
    center-coordinates (cx, cy, w, h) every 0.45 s so the cursor loop NEVER
    blocks on D-Bus IPC.
  - Pure-math snap_pull() and honey_scale() are deterministic, unit-tested,
    and safe in apps with no accessibility tree (PDFs, canvas, games).
"""
from __future__ import annotations

import math
import threading
import time
from typing import Iterable, Optional

CLICKABLE_ROLE_NAMES = frozenset({
    "push button",
    "toggle button",
    "link",
    "page tab",
    "menu item",
    "check menu item",
    "radio menu item",
    "check box",
    "radio button",
    "combo box",
    "entry",
    "text",
    "icon",
    "list item",
    "tree item",
    "tool button",
})


def compute_snap_delta(
    x: float,
    y: float,
    speed_px_s: float,
    targets: Iterable[tuple[float, float, float, float]],
    radius_px: float = 20.0,
    max_speed_px_s: float = 140.0,
    strength: float = 0.12,
    dt_s: float = 0.015,
    vx: Optional[float] = None,
    vy: Optional[float] = None,
) -> tuple[float, float, Optional[tuple[float, float]]]:
    """
    Compute a gentle, crowd-aware, direction-gated magnetic pull toward the nearest clickable center.

    - Shrinks default capture radius to 20 px so neighboring buttons don't fight each other.
    - When cursor velocity (vx, vy) moves AWAY from the button center (dot <= 0, speed > 25 px/s),
      pull drops to (0, 0) immediately so leaving a button or reaching a neighbor feels effortless.
    - If another target sits within 45 px of the closest target, caps effective radius to
      0.4 * min_neighbor_dist to guarantee zero overlapping gravity wells.
    """
    if radius_px <= 1.0 or speed_px_s > max_speed_px_s:
        return 0.0, 0.0, None

    valid: list[tuple[float, float]] = []
    best_dist = float("inf")
    best_center: Optional[tuple[float, float]] = None
    for cx, cy, w, h in targets:
        if w > 420.0 or h > 160.0 or w < 6.0 or h < 6.0:
            continue
        valid.append((cx, cy))
        d = math.hypot(cx - x, cy - y)
        if d < best_dist:
            best_dist = d
            best_center = (cx, cy)

    if best_center is None or best_dist < 2.5 or best_dist > radius_px:
        return 0.0, 0.0, None

    # Auto-prevent overlapping wells: cap radius when another button sits within 45 px
    eff_radius = radius_px
    min_neighbor = float("inf")
    for cx, cy in valid:
        if cx == best_center[0] and cy == best_center[1]:
            continue
        nd = math.hypot(cx - best_center[0], cy - best_center[1])
        if nd < min_neighbor:
            min_neighbor = nd
    if min_neighbor < 45.0:
        eff_radius = min(eff_radius, max(0.0, 0.4 * min_neighbor))
        if best_dist > eff_radius or eff_radius <= 2.5:
            return 0.0, 0.0, None

    to_x = best_center[0] - x
    to_y = best_center[1] - y
    # Directional velocity gate: zero pull the instant the user steers AWAY from this target
    if vx is not None and vy is not None:
        v_mag = math.hypot(vx, vy)
        if v_mag > 25.0 and (vx * to_x + vy * to_y) <= 0.0:
            return 0.0, 0.0, None

    # Smooth falloff: stronger when slow AND close to button center
    speed_factor = max(0.0, 1.0 - (speed_px_s / max(1.0, max_speed_px_s)))
    dist_factor = (1.0 - (best_dist / eff_radius)) ** 1.2
    alpha = min(0.45, strength * speed_factor * (0.35 + 0.65 * dist_factor) * (dt_s / 0.015))
    return to_x * alpha, to_y * alpha, best_center


class MagneticAtspiSnapper:
    """
    Thread-safe Ubuntu AT-SPI2 clickable-target cache + smooth gravity pull + honey friction.
    Degrades gracefully to a no-op if Atspi bindings are missing or targets == 0.
    """

    def __init__(
        self,
        screen_w: int = 1366,
        screen_h: int = 768,
        enabled: bool = True,
        radius_px: float = 20.0,
        refresh_s: float = 0.45,
        max_nodes: int = 600,
        pull_enabled: bool = False,
        honey_enabled: bool = False,
    ):
        self.screen_w = int(screen_w)
        self.screen_h = int(screen_h)
        self.enabled = bool(enabled)
        self.pull_enabled = bool(pull_enabled)
        self.honey_enabled = bool(honey_enabled)
        self.radius_px = max(0.0, min(90.0, float(radius_px)))
        self.refresh_s = max(0.2, float(refresh_s))
        self.max_nodes = int(max_nodes)

        self._lock = threading.Lock()
        self._targets: list[tuple[float, float, float, float]] = []
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.available = False
        self.last_target_count = 0
        self.last_snapped = False
        self.last_honey_scale = 1.0
        self.last_error: Optional[str] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._poll_loop, name="atspi-snapper", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def set_config(
        self,
        enabled: Optional[bool] = None,
        radius_px: Optional[float] = None,
        pull_enabled: Optional[bool] = None,
        honey_enabled: Optional[bool] = None,
    ) -> dict:
        if enabled is not None:
            self.enabled = bool(enabled)
        if radius_px is not None:
            self.radius_px = max(0.0, min(90.0, float(radius_px)))
        if pull_enabled is not None:
            self.pull_enabled = bool(pull_enabled)
        if honey_enabled is not None:
            self.honey_enabled = bool(honey_enabled)
        return self.status()

    def set_targets_for_test(self, targets: list[tuple[float, float, float, float]]) -> None:
        with self._lock:
            self._targets = list(targets)
            self.last_target_count = len(self._targets)

    def pull(
        self,
        x: float,
        y: float,
        speed_px_s: float,
        dt_s: float = 0.015,
        vx: Optional[float] = None,
        vy: Optional[float] = None,
    ) -> tuple[float, float]:
        if not self.enabled or not self.pull_enabled or self.radius_px <= 1.0:
            self.last_snapped = False
            return 0.0, 0.0
        with self._lock:
            targets = list(self._targets)
        if not targets:
            self.last_snapped = False
            return 0.0, 0.0
        dx, dy, hit = compute_snap_delta(
            x=x,
            y=y,
            speed_px_s=speed_px_s,
            targets=targets,
            radius_px=self.radius_px,
            dt_s=dt_s,
            vx=vx,
            vy=vy,
        )
        self.last_snapped = hit is not None
        return dx, dy

    def is_hovering(self, x: float, y: float, pad_px: float = 8.0) -> bool:
        """
        Return True if (x, y) is inside (or within pad_px of) any cached AT-SPI2 clickable target.
        Targets are stored as center coordinates (cx, cy, w, h).
        """
        with self._lock:
            targets = list(self._targets)
        for cx, cy, tw, th in targets:
            if tw > 420.0 or th > 160.0 or tw < 6.0 or th < 6.0:
                continue
            hw = 0.5 * tw + pad_px
            hh = 0.5 * th + pad_px
            if (cx - hw) <= x <= (cx + hw) and (cy - hh) <= y <= (cy + hh):
                return True
        return False

    def honey_scale(
        self,
        x: float,
        y: float,
        speed_px_s: float,
        min_scale: float = 0.72,
        max_speed_px_s: float = 180.0,
        pad_px: float = 2.0,
        vx: Optional[float] = None,
        vy: Optional[float] = None,
    ) -> float:
        """
        Sticky Semantic Target ("honey friction") velocity scale in [min_scale, 1.0].
        Fails soft to 1.0 when disabled, during fast sweeps, when AT-SPI2 targets == 0,
        or when velocity (vx, vy) moves AWAY from the hovered button center.
        """
        if not self.enabled or not self.honey_enabled or speed_px_s >= max_speed_px_s:
            self.last_honey_scale = 1.0
            return 1.0
        with self._lock:
            targets = list(self._targets)
        hit_center: Optional[tuple[float, float]] = None
        for cx, cy, tw, th in targets:
            if tw > 420.0 or th > 160.0 or tw < 6.0 or th < 6.0:
                continue
            if (cx - 0.5 * tw - pad_px) <= x <= (cx + 0.5 * tw + pad_px) and (cy - 0.5 * th - pad_px) <= y <= (cy + 0.5 * th + pad_px):
                hit_center = (cx, cy)
                break
        if hit_center is None:
            self.last_honey_scale = 1.0
            return 1.0
        if vx is not None and vy is not None:
            v_mag = math.hypot(vx, vy)
            if v_mag > 25.0 and (vx * (hit_center[0] - x) + vy * (hit_center[1] - y)) <= 0.0:
                self.last_honey_scale = 1.0
                return 1.0
        slowness = max(0.0, 1.0 - (speed_px_s / max(1.0, max_speed_px_s)))
        scale = 1.0 - (1.0 - max(0.35, min(1.0, float(min_scale)))) * slowness
        self.last_honey_scale = scale
        return scale

    def _collect_targets(self) -> list[tuple[float, float, float, float]]:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        desktop = Atspi.get_desktop(0)
        found: list[tuple[float, float, float, float]] = []
        visited = 0
        stack = []
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if app is not None:
                stack.append(app)

        while stack and visited < self.max_nodes:
            node = stack.pop()
            visited += 1
            try:
                role = (node.get_role_name() or "").lower()
                if role in CLICKABLE_ROLE_NAMES:
                    comp = node.get_component_iface()
                    if comp is not None:
                        ext = comp.get_extents(Atspi.CoordType.SCREEN)
                        w, h = float(ext.width), float(ext.height)
                        cx, cy = float(ext.x) + 0.5 * w, float(ext.y) + 0.5 * h
                        if 6.0 <= w <= 420.0 and 6.0 <= h <= 160.0:
                            if 0.0 <= cx <= self.screen_w and 0.0 <= cy <= self.screen_h:
                                found.append((cx, cy, w, h))
                cnt = node.get_child_count()
                if cnt > 0 and len(stack) < self.max_nodes:
                    for j in range(min(cnt, 48)):
                        ch = node.get_child_at_index(j)
                        if ch is not None:
                            stack.append(ch)
            except Exception:
                continue
        return found

    def _poll_loop(self) -> None:
        while not self._stop.is_set():
            if not self.enabled:
                time.sleep(self.refresh_s)
                continue
            try:
                items = self._collect_targets()
                with self._lock:
                    self._targets = items
                    self.last_target_count = len(items)
                self.available = True
                self.last_error = None
            except Exception as ex:
                self.available = False
                self.last_error = str(ex)
            self._stop.wait(self.refresh_s)

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "pull_enabled": self.pull_enabled,
            "honey_enabled": self.honey_enabled,
            "available": self.available,
            "radius_px": round(self.radius_px, 0),
            "targets": self.last_target_count,
            "snapped": self.last_snapped,
            "honey_scale": round(self.last_honey_scale, 2),
            "error": self.last_error,
        }
