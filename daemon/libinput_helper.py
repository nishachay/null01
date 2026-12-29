"""Read/toggle Ubuntu GNOME libinput mouse acceleration profile."""
import shutil
import subprocess

SCHEMA = "org.gnome.desktop.peripherals.mouse"


def get_libinput_status() -> dict:
    if shutil.which("gsettings") is None:
        return {"available": False, "accel_profile": "unknown", "speed": None}
    try:
        prof = (
            subprocess.check_output(
                ["gsettings", "get", SCHEMA, "accel-profile"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2.0,
            )
            .strip()
            .strip("'")
        )
        speed_raw = (
            subprocess.check_output(
                ["gsettings", "get", SCHEMA, "speed"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2.0,
            )
            .strip()
        )
        return {
            "available": True,
            "accel_profile": prof,
            "speed": float(speed_raw),
        }
    except Exception as ex:
        return {"available": False, "accel_profile": "unknown", "speed": None, "error": str(ex)}


def set_accel_profile(profile: str) -> dict:
    if profile not in ("flat", "default", "adaptive"):
        return {"ok": False, "error": f"Invalid accel profile: {profile}"}
    if shutil.which("gsettings") is None:
        return {"ok": False, "error": "gsettings not available"}
    try:
        subprocess.check_call(
            ["gsettings", "set", SCHEMA, "accel-profile", profile],
            timeout=2.0,
        )
        st = get_libinput_status()
        st["ok"] = True
        return st
    except Exception as ex:
        return {"ok": False, "error": str(ex)}
