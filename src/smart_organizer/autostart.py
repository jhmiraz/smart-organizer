"""Start at login: a systemd user service on Linux, the per-user Run registry key on Windows."""
import os
import subprocess
import sys
from pathlib import Path

NAME = "smart-organizer"
UNIT = f"{NAME}.service"


def command() -> list:
    if getattr(sys, "frozen", False):  # PyInstaller build; inside an AppImage use the AppImage itself
        return [os.environ.get("APPIMAGE") or sys.executable, "run"]
    exe = sys.executable
    if os.name == "nt":  # pythonw = no console window at login
        exe = str(Path(exe).with_name("pythonw.exe")) if Path(exe).with_name("pythonw.exe").exists() else exe
    return [exe, "-m", "smart_organizer", "run"]


def unit_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "systemd" / "user" / UNIT


def _systemd_quote(arg: str) -> str:
    # systemd's own quoting (not shell): paths like "/mnt/all projects/..." must survive
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def unit_text(cmd: list) -> str:
    return f"""[Unit]
Description=Smart Organizer (AI file organizer)
After=graphical-session.target

[Service]
ExecStart={" ".join(_systemd_quote(c) for c in cmd)}
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
"""


def _systemctl(*args):
    subprocess.run(["systemctl", "--user", *args], check=True)


def install() -> str:
    cmd = command()
    if sys.platform.startswith("linux"):
        path = unit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(unit_text(cmd))
        _systemctl("daemon-reload")
        _systemctl("enable", "--now", UNIT)
        return f"Starts at login now (systemd user service {path}). Logs: journalctl --user -u {NAME}"
    if os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                            0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(cmd))
        return "Starts at login now (Windows startup list)."
    raise OSError("auto-start is supported on Linux (systemd) and Windows")


def uninstall() -> str:
    if sys.platform.startswith("linux"):
        path = unit_path()
        if path.exists():
            subprocess.run(["systemctl", "--user", "disable", "--now", UNIT])
            path.unlink()
            _systemctl("daemon-reload")
        return "Auto-start removed."
    if os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                            0, winreg.KEY_SET_VALUE) as key:
            try:
                winreg.DeleteValue(key, NAME)
            except FileNotFoundError:
                pass
        return "Auto-start removed."
    raise OSError("auto-start is supported on Linux (systemd) and Windows")
