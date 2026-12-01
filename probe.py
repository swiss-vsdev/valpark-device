#!/usr/bin/env python3
"""Probe GNSS, MPU-6050 et accès Internet du boîtier.

 Usage: sudo -u valpark PYTHONPATH=/opt/valpark .venv/bin/python probe.py
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time


def probe_gnss() -> tuple[bool, str]:
    from valpark.sensors import Gnss, find_at_port

    port = find_at_port("/dev/ttyUSB2")
    if port is None:
        return False, "aucun port AT trouvé"
    gnss = Gnss(port)
    time.sleep(2)
    sample = gnss.read()
    if sample and sample.lat is not None:
        return True, f"{port} fix {sample.lat:.5f},{sample.lon:.5f} ts={sample.ts}"
    return False, f"{port} pas de fix (antenne/ciel dégagé ?)"


def probe_mpu() -> tuple[bool, str]:
    from valpark.config import Config
    from valpark.sensors import Accel

    cfg = Config.load()
    delta = Accel(cfg.i2c_bus, cfg.mpu_address).read_delta_mg()
    return delta < 500, f"0x{cfg.mpu_address:02x} delta={delta:.1f} mg"


def probe_internet() -> tuple[bool, str]:
    if shutil.which("curl") is None:
        return False, "curl absent"
    checks = [("défaut", None)]
    for name, link in (("4G", "usb0"), ("WiFi", "wlan0")):
        if os.path.exists("/sys/class/net/" + link):
            checks.append((name, link))

    messages = []
    ok = True
    for name, link in checks:
        command = ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", "8"]
        if link:
            command.extend(("--interface", link))
        command.append("https://example.com")
        result = subprocess.run(command, capture_output=True, text=True)
        good = result.returncode == 0 and result.stdout.strip() == "200"
        ok = ok and good
        messages.append(f"{name}={'OK' if good else 'FAIL'}")
    return ok, " ".join(messages)


def safe(function) -> tuple[bool, str]:
    try:
        return function()
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def main() -> int:
    results = [
        ("GNSS", *safe(probe_gnss)),
        ("MPU-6050", *safe(probe_mpu)),
        ("Internet", *safe(probe_internet)),
    ]
    for name, ok, detail in results:
        print(f"{name:10} {'OK  ' if ok else 'WARN'} {detail}")

    # Pas de fix GNSS en intérieur : avertissement, pas une panne matérielle.
    fatal = [name for name, ok, _ in results if not ok and name != "GNSS"]
    return 1 if fatal else 0


if __name__ == "__main__":
    sys.exit(main())
