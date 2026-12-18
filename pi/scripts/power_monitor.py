#!/usr/bin/env python3
"""Pi 5 power/thermal/capture telemetry logger for battery and walking tests.

Samples `vcgencmd pmic_read_adc`, `get_throttled`, temperature, CPU frequency,
network stream rate and the piScan capture API once per second into a CSV.
The file is flushed every sample; a power cut loses at most the current row.

Examples:
  power_monitor.py --label wall-idle --duration 60
  power_monitor.py --label battery-capture --duration 300
  power_monitor.py --report ~/piscan-power/power-20261217.csv
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

DEFAULT_OUT_DIR = Path.home() / "piscan-power"
DEFAULT_CAPTURE_URL = "http://127.0.0.1:8787/captures"
DEFAULT_INTERVAL = 1.0

PMIC_COLUMNS = {
    "EXT5V": "ext5v_v",
    "HDMI_V": "hdmi_v",
    "3V3_SYS_V": "3v3_sys_v",
    "3V3_SYS_A": "3v3_sys_a",
    "1V8_SYS_A": "1v8_sys_a",
    "1V1_SYS_A": "1v1_sys_a",
    "0V8_SW_A": "0v8_sw_a",
    "VDD_CORE_V": "vdd_core_v",
    "VDD_CORE_A": "vdd_core_a",
}

COLUMNS = [
    "utc_iso",
    "monotonic_s",
    "uptime_s",
    "boot_id",
    "label",
    "throttled_hex",
    "under_voltage_now",
    "freq_capped_now",
    "throttled_now",
    "soft_temp_now",
    "under_voltage_since_boot",
    "freq_capped_since_boot",
    "throttled_since_boot",
    "soft_temp_since_boot",
    "temp_c",
    "ext5v_v",
    "hdmi_v",
    "3v3_sys_v",
    "3v3_sys_a",
    "1v8_sys_a",
    "1v1_sys_a",
    "0v8_sw_a",
    "vdd_core_v",
    "vdd_core_a",
    "cpu_freq_mhz_avg",
    "cpu_freq_mhz_max",
    "load1",
    "eth0_rx_pps",
    "capture_state",
    "capture_frames",
    "capture_points",
    "capture_elapsed_s",
    "capture_name",
    "capture_error",
    "disk_free_mb",
]

_PMIC_LINE = re.compile(
    r"^\s*(\S+)\s+(current|volt)\((\d+)\)=([-0-9.]+)([AV])\s*$"
)
_TEMP = re.compile(r"temp=([-0-9.]+)")

THROTTLE_BITS = [
    (0, "under_voltage_now"),
    (1, "freq_capped_now"),
    (2, "throttled_now"),
    (3, "soft_temp_now"),
    (16, "under_voltage_since_boot"),
    (17, "freq_capped_since_boot"),
    (18, "throttled_since_boot"),
    (19, "soft_temp_since_boot"),
]


def _run(command: list[str], timeout: float = 1.5) -> str:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def _read_text(path: str | Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _num(value: str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _pmic_values() -> dict[str, float | None]:
    values = {column: None for column in PMIC_COLUMNS.values()}
    text = _run(["vcgencmd", "pmic_read_adc"])
    for line in text.splitlines():
        match = _PMIC_LINE.match(line)
        if not match:
            continue
        name, kind, _index, raw, unit = match.groups()
        column = None
        if name.startswith("EXT5V") and kind == "volt":
            column = "ext5v_v"
        else:
            column = PMIC_COLUMNS.get(f"{name}_{unit}") or PMIC_COLUMNS.get(name)
        if column is None and name in PMIC_COLUMNS:
            column = PMIC_COLUMNS[name]
        if column:
            values[column] = float(raw)
    return values


def _throttled() -> tuple[str, int, dict[str, int]]:
    text = _run(["vcgencmd", "get_throttled"])
    match = re.search(r"0x([0-9a-fA-F]+)", text)
    raw = int(match.group(1), 16) if match else 0
    flags = {name: 1 if raw & (1 << bit) else 0 for bit, name in THROTTLE_BITS}
    return match.group(0) if match else "0x0", raw, flags


def _temperature() -> float | None:
    text = _run(["vcgencmd", "measure_temp"])
    match = _TEMP.search(text)
    return float(match.group(1)) if match else None


def _cpu_freq() -> tuple[float | None, float | None]:
    freqs: list[float] = []
    for path in sorted(Path("/sys/devices/system/cpu").glob("cpu[0-9]*/cpufreq/scaling_cur_freq")):
        try:
            freqs.append(float(path.read_text(encoding="ascii").strip()) / 1000.0)
        except (OSError, ValueError):
            continue
    if not freqs:
        return None, None
    return sum(freqs) / len(freqs), max(freqs)


def _capture_status(url: str) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=0.6) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict):
            return {}
        return payload
    except Exception:
        return {}


class EthRate:
    def __init__(self, interface: str = "eth0"):
        self.path = Path(f"/sys/class/net/{interface}/statistics/rx_packets")
        self.last_time: float | None = None
        self.last_count: int | None = None

    def sample(self, now: float) -> float | None:
        try:
            count = int(self.path.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            return None
        rate = None
        if self.last_time is not None and now > self.last_time and self.last_count is not None:
            rate = (count - self.last_count) / (now - self.last_time)
        self.last_time = now
        self.last_count = count
        return rate


def sample_row(
    label: str,
    capture_url: str,
    eth: EthRate,
    started_monotonic: float,
) -> tuple[dict, list[str]]:
    now = time.time()
    monotonic = time.monotonic()
    boot_id = _read_text("/proc/sys/kernel/random/boot_id")
    uptime = _num(_read_text("/proc/uptime").split()[0] if _read_text("/proc/uptime") else None)
    throttled_hex, _raw, flags = _throttled()
    pmic = _pmic_values()
    temp = _temperature()
    freq_avg, freq_max = _cpu_freq()
    capture = _capture_status(capture_url)
    eth_pps = eth.sample(monotonic)
    try:
        disk_free_mb = shutil.disk_usage(Path.home() / "piscan-test-data").free / (1024 * 1024)
    except OSError:
        disk_free_mb = None
    row = {
        "utc_iso": dt.datetime.fromtimestamp(now, tz=dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "monotonic_s": f"{monotonic - started_monotonic:.3f}",
        "uptime_s": f"{uptime:.1f}" if uptime is not None else "",
        "boot_id": boot_id,
        "label": label,
        "throttled_hex": throttled_hex,
        **flags,
        "temp_c": f"{temp:.1f}" if temp is not None else "",
        **{key: "" if value is None else f"{value:.5f}" for key, value in pmic.items()},
        "cpu_freq_mhz_avg": f"{freq_avg:.1f}" if freq_avg is not None else "",
        "cpu_freq_mhz_max": f"{freq_max:.1f}" if freq_max is not None else "",
        "load1": f"{os.getloadavg()[0]:.2f}",
        "eth0_rx_pps": f"{eth_pps:.1f}" if eth_pps is not None else "",
        "capture_state": capture.get("state", ""),
        "capture_frames": capture.get("frames", ""),
        "capture_points": capture.get("points", ""),
        "capture_elapsed_s": capture.get("elapsed_s", ""),
        "capture_name": capture.get("name") or "",
        "capture_error": capture.get("error") or "",
        "disk_free_mb": f"{disk_free_mb:.1f}" if disk_free_mb is not None else "",
    }
    events = []
    for bit, name in THROTTLE_BITS[:4]:
        if flags[name]:
            events.append(name)
    return row, events


def report(path: Path) -> int:
    rows: list[dict] = []
    try:
        with path.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                rows.append(row)
    except OSError as exc:
        print(f"ERROR cannot read {path}: {exc}", file=sys.stderr)
        return 2
    if not rows:
        print(f"{path}: no samples")
        return 0

    def col(name: str) -> list[float]:
        values = []
        for row in rows:
            value = _num(row.get(name))
            if value is not None:
                values.append(value)
        return values

    def stat(name: str, label: str, fmt: str = ".3f") -> str:
        values = col(name)
        if not values:
            return f"{label}: no data"
        return (
            f"{label}: min={min(values):{fmt}} max={max(values):{fmt}} "
            f"first={values[0]:{fmt}} last={values[-1]:{fmt}}"
        )

    boots = sorted({row.get("boot_id", "") for row in rows if row.get("boot_id")})
    under_now = sum(1 for row in rows if row.get("under_voltage_now") == "1")
    since_boot = sum(1 for row in rows if row.get("under_voltage_since_boot") == "1")
    print(f"file: {path}")
    print(f"samples: {len(rows)}  window: {rows[0].get('utc_iso')} .. {rows[-1].get('utc_iso')}")
    print(f"boots: {len(boots)}  under-voltage now samples: {under_now}  since-boot flagged samples: {since_boot}")
    print(stat("ext5v_v", "EXT5V_V (V)"))
    print(stat("vdd_core_v", "VDD_CORE_V (V)"))
    print(stat("vdd_core_a", "VDD_CORE_A (A)"))
    print(stat("temp_c", "temperature (C)", ".1f"))
    print(stat("cpu_freq_mhz_max", "CPU max MHz", ".0f"))
    frames = col("capture_frames")
    if frames:
        print(f"capture frames: {frames[0]:.0f} -> {frames[-1]:.0f}")
    if "eth0_rx_pps" in rows[0]:
        rates = col("eth0_rx_pps")
        if rates:
            print(f"eth0 RX pkt/s: min={min(rates):.1f} max={max(rates):.1f}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--report", type=Path, help="print a summary for an existing CSV and exit")
    parser.add_argument("--label", default="run")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL)
    parser.add_argument("--duration", type=float, default=0.0, help="seconds (0 = until stopped)")
    parser.add_argument("--capture-url", default=DEFAULT_CAPTURE_URL)
    parser.add_argument("--interface", default="eth0")
    args = parser.parse_args(argv)
    if args.report is not None:
        return report(args.report)
    if args.interval < 0.2:
        print("ERROR --interval must be >= 0.2s", file=sys.stderr)
        return 2

    args.out_dir.mkdir(parents=True, exist_ok=True)
    day = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d")
    path = args.out_dir / f"power-{day}.csv"
    needs_header = not path.exists() or path.stat().st_size == 0
    handle = path.open("a", newline="", encoding="utf-8")
    writer = csv.DictWriter(handle, fieldnames=COLUMNS, extrasaction="ignore")
    if needs_header:
        writer.writeheader()
        handle.flush()
    print(f"power monitor -> {path} (label={args.label}, interval={args.interval}s)", flush=True)

    eth = EthRate(args.interface)
    started = time.monotonic()
    deadline = started + args.duration if args.duration > 0 else None
    last_flags: tuple[int, ...] | None = None
    rows: list[dict] = []
    try:
        while True:
            now = time.monotonic()
            row, events = sample_row(args.label, args.capture_url, eth, started)
            writer.writerow(row)
            handle.flush()
            rows.append(row)
            flag_key = tuple(row[name] for _bit, name in THROTTLE_BITS[:4])
            if last_flags is not None and flag_key != last_flags and any(flag_key):
                print(
                    f"EVENT {row['utc_iso']} throttled={row['throttled_hex']} "
                    f"EXT5V={row['ext5v_v']} temp={row['temp_c']} capture={row['capture_state']} "
                    f"flags={','.join(events) or 'cleared'}",
                    flush=True,
                )
            last_flags = flag_key
            if deadline is not None and time.monotonic() >= deadline:
                break
            sleep_for = max(0.0, args.interval - (time.monotonic() - now))
            if deadline is not None:
                sleep_for = min(sleep_for, max(0.0, deadline - time.monotonic()))
            if sleep_for > 0:
                time.sleep(sleep_for)
    except KeyboardInterrupt:
        pass
    finally:
        handle.flush()
        try:
            os.fsync(handle.fileno())
        except OSError:
            pass
        handle.close()
    print(f"recorded {len(rows)} samples -> {path}", flush=True)
    report(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
