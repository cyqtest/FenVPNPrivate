"""Assemble the portable distribution (PyInstaller onefile + assets + zip).

Usage:
    venv\\Scripts\\python build\\build_portable.py

Outputs:
    dist\\FanVPNPrivate-Portable\\
    dist\\FanVPNPrivate-Portable-v<version>.zip
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent import __version__  # noqa: E402

DIST = ROOT / "dist"
PORTABLE_NAME = "FanVPNPrivate-Portable"
PORTABLE = DIST / PORTABLE_NAME
WORK = ROOT / "build" / "pyinstaller"

ENTRY_POINTS = {
    "CoreService": ROOT / "build" / "entries" / "core_service_entry.py",
    "NativeHost": ROOT / "build" / "entries" / "native_host_entry.py",
}

XRAY_FILES = ("xray.exe", "geoip.dat", "geosite.dat", "wintun.dll", "LICENSE", "LICENSE-Wintun")
HOST_FILES = (
    "com.fanvpnprivate.chrome.json",
    "com.fanvpnprivate.edge.json",
)


def run_pyinstaller(name: str, entry: Path) -> Path:
    output = DIST / f"{name}.exe"
    if output.exists():
        output.unlink()
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--clean",
        "--noconfirm",
        "--onefile",
        "--noconsole",
        "--name",
        name,
        "--specpath",
        str(WORK),
        "--distpath",
        str(DIST),
        "--workpath",
        str(WORK / "work"),
        "--paths",
        str(ROOT),
        str(entry),
    ]
    print("+", " ".join(command))
    subprocess.run(command, check=True, cwd=str(ROOT))
    if not output.exists():
        raise SystemExit(f"PyInstaller did not produce {output}")
    return output


def assemble() -> None:
    if PORTABLE.exists():
        shutil.rmtree(PORTABLE)
    PORTABLE.mkdir(parents=True)

    for name in ENTRY_POINTS:
        shutil.copy2(DIST / f"{name}.exe", PORTABLE / f"{name}.exe")

    xray_src = ROOT / "Xray-windows-64"
    for item in XRAY_FILES:
        src = xray_src / item
        if src.exists():
            shutil.copy2(src, PORTABLE / item)

    shutil.copytree(ROOT / "extension" / "chrome", PORTABLE / "extension" / "chrome")
    shutil.copytree(ROOT / "extension" / "edge", PORTABLE / "extension" / "edge")
    shutil.copy2(ROOT / "extension" / "README.txt", PORTABLE / "extension" / "README.txt")

    hosts_dir = PORTABLE / "hosts"
    hosts_dir.mkdir()
    for item in HOST_FILES:
        shutil.copy2(ROOT / "installer" / "native-host" / item, hosts_dir / item)
    for item in ("native-host-chrome.cmd", "native-host-edge.cmd"):
        target = hosts_dir / item
        shutil.copy2(ROOT / "build" / "templates" / item, target)
        _ensure_crlf(target)  # cmd.exe is picky about batch line endings
    for item in ("Register-NativeHosts.ps1", "Unregister-NativeHosts.ps1"):
        shutil.copy2(ROOT / "build" / "templates" / item, PORTABLE / item)

    shutil.copy2(ROOT / "build" / "templates" / "README-Portable.md", PORTABLE / "README-Portable.md")


def _ensure_crlf(path: Path) -> None:
    data = path.read_bytes()
    text = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    if text != data:
        path.write_bytes(text)


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    for name, entry in ENTRY_POINTS.items():
        run_pyinstaller(name, entry)
    assemble()

    archive = shutil.make_archive(
        str(DIST / f"{PORTABLE_NAME}-v{__version__}"),
        "zip",
        root_dir=str(DIST),
        base_dir=PORTABLE_NAME,
    )
    print(f"portable dir: {PORTABLE}")
    print(f"portable zip: {archive}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
