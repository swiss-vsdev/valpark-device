"""Lectures GNSS (SIM7600 via AT) et accéléromètre (MPU-6050 via I²C)."""
from __future__ import annotations

import glob
import logging
import math
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import Config

log = logging.getLogger("valpark")


@dataclass
class Sample:
    ts: str | None
    time_source: str  # gnss | ntp | none
    lat: float | None
    lon: float | None
    speed_kmh: float | None
    accel_delta_mg: float  # écart à 1 g
    cpu_temp_c: float | None = None


def _dmm_to_deg(value: str, hemi: str) -> float:
    """ddmm.mmmmm + N/S/E/W → degrés décimaux signés."""
    raw = float(value)
    degrees = math.floor(raw / 100)
    decimal = degrees + (raw - degrees * 100) / 60
    return -decimal if hemi in ("S", "W") else decimal


def parse_cgpsinfo(text: str) -> Sample | None:
    """Parse `+CGPSINFO: lat,N,lon,E,date,time,alt,speed,course`."""
    parts = [part.strip() for part in text.split(",")]
    if len(parts) < 6 or not parts[0] or not parts[2] or not parts[4] or not parts[5]:
        return None
    lat = _dmm_to_deg(parts[0], parts[1])
    lon = _dmm_to_deg(parts[2], parts[3])
    # Certains firmwares ajoutent ".0" (ou des décimales) à l'heure : ne garder que les chiffres.
    date = "".join(char for char in parts[4] if char.isdigit())
    clock = "".join(char for char in parts[5] if char.isdigit())[:6]
    if len(date) != 6 or len(clock) != 6:
        return None
    stamp = datetime.strptime(date + clock, "%d%m%y%H%M%S").replace(tzinfo=timezone.utc)
    speed_knots = float(parts[7]) if len(parts) > 7 and parts[7] else 0.0
    return Sample(
        ts=stamp.isoformat(timespec="seconds").replace("+00:00", "Z"),
        time_source="gnss",
        lat=round(lat, 6),
        lon=round(lon, 6),
        speed_kmh=round(speed_knots * 1.852, 1),
        accel_delta_mg=0.0,
    )


class Gnss:
    """Modem SIM7600 : GNSS interrogé une fois par minute via AT+CGPSINFO."""

    def __init__(self, port: str):
        import serial

        self.ser = serial.Serial(port, 115200, timeout=2)
        self._at("AT+CGPS=1")

    def _at(self, command: str) -> str:
        self.ser.write((command + "\r\n").encode())
        time.sleep(0.3)
        return self.ser.read(self.ser.in_waiting or 4096).decode(errors="replace")

    def read(self) -> Sample | None:
        output = self._at("AT+CGPSINFO")
        for line in output.splitlines():
            if line.startswith("+CGPSINFO:"):
                return parse_cgpsinfo(line.split(":", 1)[1])
        return None


class MockGnss:
    def read(self) -> Sample | None:
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        return Sample(stamp, "gnss", 46.227927, 7.357722, 0.0, 0.0)


class Accel:
    """MPU-6050 sur I²C : magnitude du vecteur accélération, écart à 1 g en mg."""

    def __init__(self, bus: int, address: int):
        from smbus2 import SMBus

        self.bus = SMBus(bus)
        self.address = address
        # Le MPU-6050 sort de veille avec le bit 6 de PWR_MGMT_1 posé : le réveiller.
        self.bus.write_byte_data(self.address, 0x6B, 0x00)

    def read_delta_mg(self) -> float:
        """Pic sur ~0,5 s : une secousse brève doit être vue par l'échantillonnage minute."""
        best = 0.0
        for _ in range(10):
            data = self.bus.read_i2c_block_data(self.address, 0x3B, 6)
            axes = [int.from_bytes(data[i : i + 2], "big", signed=True) for i in (0, 2, 4)]
            magnitude_g = math.sqrt(sum(axis * axis for axis in axes)) / 16384.0
            best = max(best, abs(magnitude_g - 1.0) * 1000)
            time.sleep(0.05)
        return best


class MockAccel:
    def read_delta_mg(self) -> float:
        return 0.0


class NoGnss:
    """Pas de fix : le serveur datera l'événement à la réception."""

    def read(self) -> Sample | None:
        return None


def find_at_port(preferred: str) -> str | None:
    """Le modem change de numéro de port (ttyUSB2 → 3/4…) après changement de mode USB."""
    candidates = [preferred] if preferred and os.path.exists(preferred) else []
    for pattern in ("/dev/ttyUSB*", "/dev/ttyACM*"):
        candidates.extend(p for p in sorted(glob.glob(pattern)) if p not in candidates)
    for port in candidates:
        try:
            import serial

            with serial.Serial(port, 115200, timeout=1) as ser:
                ser.write(b"AT\r\n")
                time.sleep(0.3)
                answer = ser.read(ser.in_waiting or 512).decode(errors="replace")
            if "OK" in answer:
                return port
        except Exception:
            continue
    return None


def make_sensors(cfg: Config):
    if cfg.sensors_mocked:
        return MockGnss(), MockAccel()
    port = find_at_port(cfg.gnss_port)
    if port is None:
        log.warning("GNSS indisponible : aucun port AT ne répond")
        gnss = NoGnss()
    else:
        try:
            gnss = Gnss(port)
        except Exception as exc:
            log.warning("GNSS indisponible (%s) : événements sans position", exc)
            gnss = NoGnss()
    try:
        accel = Accel(cfg.i2c_bus, cfg.mpu_address)
    except Exception as exc:
        log.warning("accéléromètre indisponible (%s)", exc)
        accel = MockAccel()
    return gnss, accel


def cpu_temperature() -> float | None:
    try:
        return int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
    except (OSError, ValueError):
        return None


def read_sample(gnss, accel) -> Sample:
    """Un échantillon : position GNSS + accel, ou heure de réception si pas de fix."""
    try:
        fix = gnss.read()
    except Exception:
        fix = None
    try:
        delta_mg = accel.read_delta_mg()
    except Exception:
        delta_mg = 0.0

    if fix is None:
        return Sample(None, "none", None, None, None, delta_mg, cpu_temperature())
    fix.accel_delta_mg = delta_mg
    fix.cpu_temp_c = cpu_temperature()
    return fix
