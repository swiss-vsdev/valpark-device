#!/usr/bin/env python3
"""Probe GNSS, MPU-6050 et accès Internet (avec speedtest), en boucle.

 Sur le Pi : sudo -u valpark PYTHONPATH=/opt/valpark .venv/bin/python probe.py
 Une fois : ajouter --once. Intervalle : --interval 30 (défaut 15 s).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time


def run_curl(arguments: list[str], data: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["curl", "-s", "-o", "/dev/null"] + arguments,
        input=data,
        capture_output=True,
        text=True,
    )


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
    default_ok = True
    for name, link in checks:
        args = ["-w", "%{http_code}", "--max-time", "8"]
        if link:
            args.extend(("--interface", link))
        result = run_curl(args + ["https://example.com"])
        good = result.returncode == 0 and result.stdout.strip() == "200"
        if link is None:
            default_ok = good
        messages.append(f"{name}={'OK' if good else 'FAIL'}")

    # Speedtest 4G uniquement : 50 Ko suffisent à ~0,4 Mbps, sans dépendance.
    if os.path.exists("/sys/class/net/usb0"):
        tests = [
            (
                "4G_down",
                ["-w", "%{speed_download} %{http_code}", "--max-time", "10",
                 "--interface", "usb0", "https://speed.cloudflare.com/__down?bytes=50000"],
                None,
            ),
            (
                "4G_up",
                ["-w", "%{speed_upload} %{http_code}", "--max-time", "10",
                 "--interface", "usb0", "-X", "POST",
                 "-H", "Content-Type: application/octet-stream", "--data-binary", "@-",
                 "https://speed.cloudflare.com/__up"],
                "0" * 50000,
            ),
        ]
        for label, arguments, data in tests:
            result = run_curl(arguments, data)
            parts = result.stdout.strip().split()
            if result.returncode == 0 and len(parts) == 2 and parts[1] == "200":
                try:
                    mbps = float(parts[0]) / 125_000
                    messages.append(f"{label}={mbps:.2f} Mbps")
                except ValueError:
                    messages.append(f"{label}=?")
            else:
                messages.append(f"{label}=FAIL")
    else:
        messages.append("4G_down=no-usb0 4G_up=no-usb0")

    return default_ok, " ".join(messages)


def safe(function) -> tuple[bool, str]:
    try:
        return function()
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def check_once() -> int:
    results = [
        ("GNSS", *safe(probe_gnss)),
        ("MPU-6050", *safe(probe_mpu)),
        ("Internet", *safe(probe_internet)),
    ]
    for name, ok, detail in results:
        print(f"{name:10} {'OK  ' if ok else 'WARN'} {detail}", flush=True)

    # Pas de fix GNSS en intérieur : avertissement, pas une panne matérielle.
    return 1 if any(not ok and name != "GNSS" for name, ok, _ in results) else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="un seul passage puis sortie")
    parser.add_argument("--interval", type=int, default=15, help="secondes entre deux passages")
    args = parser.parse_args()

    try:
        while True:
            print(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} ---", flush=True)
            status = check_once()
            if args.once:
                return status
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("arrêt", flush=True)
        return 0


if __name__ == "__main__":
    sys.exit(main())
