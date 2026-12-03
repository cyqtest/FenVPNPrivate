"""Generate fixed extension signing keys and inject them into manifests.

One RSA key per browser keeps the unpacked-extension ID stable across machines
and reloads. Private keys stay in build/extension-keys/ (gitignored, never
committed); only the public "key" field is written into the manifests and the
derived IDs go into the native-host manifest templates.

Usage:
    venv\\Scripts\\python build\\make_extension_keys.py [--openssl PATH]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEYS_DIR = ROOT / "build" / "extension-keys"
BROWSERS = ("chrome", "edge")

_HEX_TO_LETTER = str.maketrans("0123456789abcdef", "abcdefghijklmnop")


def find_openssl(explicit: str | None) -> str:
    if explicit:
        return explicit
    found = shutil.which("openssl")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\Git\usr\bin\openssl.exe",
        r"C:\Program Files\Git\mingw64\bin\openssl.exe",
    ):
        if Path(candidate).exists():
            return candidate
    raise SystemExit("openssl not found; pass --openssl explicitly")


def ensure_key(openssl: str, browser: str) -> tuple[str, str]:
    """Return (manifest_key, extension_id), reusing existing keys if present."""
    KEYS_DIR.mkdir(parents=True, exist_ok=True)
    pem = KEYS_DIR / f"{browser}.pem"
    der = KEYS_DIR / f"{browser}.pub.der"
    if not pem.exists():
        subprocess.run([openssl, "genrsa", "-out", str(pem), "2048"], check=True)
    if not der.exists():
        subprocess.run(
            [openssl, "rsa", "-in", str(pem), "-pubout", "-outform", "DER", "-out", str(der)],
            check=True,
        )
    der_bytes = der.read_bytes()
    manifest_key = base64.b64encode(der_bytes).decode("ascii")
    digest = hashlib.sha256(der_bytes).hexdigest()
    return manifest_key, digest[:32].translate(_HEX_TO_LETTER)


def inject_manifest_key(manifest_path: Path, key: str) -> None:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["key"] = key
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def update_host_template(browser: str, extension_id: str) -> None:
    path = ROOT / "installer" / "native-host" / f"com.fanvpnprivate.{browser}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["allowed_origins"] = [f"chrome-extension://{extension_id}/"]
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate/refresh fixed extension keys")
    parser.add_argument("--openssl", default=None, help="explicit openssl path")
    args = parser.parse_args()
    openssl = find_openssl(args.openssl)

    ids: dict[str, str] = {}
    for browser in BROWSERS:
        key, extension_id = ensure_key(openssl, browser)
        inject_manifest_key(ROOT / "extension" / browser / "manifest.json", key)
        update_host_template(browser, extension_id)
        ids[browser] = extension_id
        print(f"{browser}: id={extension_id}")

    (KEYS_DIR / "extension_ids.json").write_text(
        json.dumps(ids, indent=2) + "\n", encoding="utf-8"
    )
    print(f"private keys + ids stored in {KEYS_DIR} (gitignored)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
