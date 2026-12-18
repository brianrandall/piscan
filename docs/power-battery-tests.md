# Battery pack / voltage-sag test series (Pi 5 + touchscreen + L2)

Logger: `pi/scripts/power_monitor.py` runs as `piscan-power.service` on Pi,
writing CSV to `/home/brain/piscan-power/power-YYYYMMDD.csv` every second
(`--interval 1`). Each row records `vcgencmd pmic_read_adc` (`EXT5V_V`,
`HDMI_V`, `VDD_CORE_*`, rail currents), `get_throttled` bits, temperature,
CPU MHz, load, `eth0` RX rate, capture state/frames/points/name and free disk.
Rows are flushed each sample; a power cut loses at most one row.

Inspect:
```sh
ssh piscan 'python3 ~/Documents/piScan/pi/scripts/power_monitor.py --report ~/piscan-power/power-$(date -u +%Y%m%d).csv'
ssh piscan 'tail -n 20 ~/piscan-power/power-$(date -u +%Y%m%d).csv'
```

Pi 5 throttled bits (`get_throttled`): bit 0 = under-voltage now, 1 = ARM
frequency capped now, 2 = currently throttled, 3 = soft temperature limit;
bits 16/17/18/19 latch that the event happened since boot. Any non-zero low
bits mean the supply/cable sagged (or thermal limit triggered). `EXT5V_V` is
the Pi's 5V input rail as measured by the PMIC; watch its minimum during L2
spin-up and motor/CPU bursts. If `under_voltage`/`EXT5V` dips occur, use a
shorter/better USB-C cable and the pack's USB-C PD output (5V/5A-capable PD is
ideal; a 5V/3A port can run Pi 5 but may limit USB current).

## Test sequence

Run the logger before/while unplugging the wall supply; keep the same CSV for
the whole session and use `--label` values only if launching manual runs.

1. **Wall baseline (30-60 s):** kiosk on studio home, screen on, L2 standby.
   Expect `EXT5V_V` ~5.0-5.2 V, `throttled=0x0`, temp stable.
2. **Idle on battery (5 min):** unplug wall supply, plug Pi into battery pack
   (USB-C), leave kiosk idle. Look for stable `EXT5V_V`, no `0x1`/`0x10000`,
   no unexpected reboot (`boot_id`), temp settling.
3. **Display + browser + CPU burst (60 s):** open a 3D model / rotate camera
   and/or run a 4-core busy loop (`python3 - <<'PY'`: spawn 4 busy loops for
   60 s) while logger runs. Check minimum `EXT5V_V`, `throttled=0x0`.
4. **L2 spin-up + capture (real workload, 60-90 s):** start monitor; from
   touchscreen tap New scan (60 s warmup, L2 starts spinning ~22-25 s) and
   record a 30-60 s test scan, then Stop & Save (verify sensor goes quiet).
   Watch min `EXT5V_V` during spin-up, bits 0/16, capture frames/points and
   whether session verifies. This is the main voltage-sag test.
5. **Walking soak (10-15 min):** screen on, capture live, walk route / pan
   view, keep tower/tablet/pack USB cable strain-free. Check temperature,
   min `EXT5V_V`, any throttle flags, frame gaps/reboots; verify session with
   `piscan-pi verify`.
6. **Battery cutoff / reboot (idle or between scans, not mid-scan initially):**
   let pack reach cutoff idle or swap supply; confirm last CSV row before loss,
   logger/service/kiosk return after battery reconnection/reboot, and no scan
   data was written without a complete session. Do not intentionally yank
   power mid-recording until recovery behavior is tested with disposable data.

Report per test: duration, min/median `EXT5V_V`, max `VDD_CORE_A`, max temp,
throttle bits ever set, capture frames/points/gaps, reboots (boot_id count),
and any Pack/cable observations.

## Result — battery CPU + L2 combined test (2026-12-17 20:07 PST)

- Battery idle after switch: `EXT5V_V` ~5.18–5.21 V, `throttled=0x0`.
- Combined: 4 CPU-burning loops (all cores, 2400 MHz) started 2 s before L2
  `POST /sensor/start`, kept running through spin-up and capture, then 31 s
  capture (point stream began ~24 s after start; 1693 frames / 484,017 points
  in ~8 s of actual point packets ≈ 212 Hz) with Stop & Save + verify.
- **Voltage:** high-rate logger (0.25 s, 171 samples) recorded `EXT5V_V`
  min **5.136 V** (idle ~5.20 V), never under-voltage; `get_throttled=0x0`
  throughout (no bit 0/16/1/2 etc.). Continuous 1 Hz logger agreed
  (min 5.150 V).
- **Thermal/CPU:** max temp **71.4 °C**, CPU stayed 2400 MHz, VDD_CORE current
  peaked ~4.8 A (internal rail), no thermal throttle.
- **Capture:** `power_l2_test_12_17--3cb4e2fa` verified `OK` (3 files,
  8,387,185 bytes); live stats 0 CRC / malformed / gaps; sensor returned to
  standby (`eth0` RX 0/s).
- Observation: switching from wall to battery caused a Pi reboot (two boot IDs
  in the continuous log); the logger auto-started and no under-voltage bits
  were set on battery. Test created a preserved live scan in its own project;
  Mac watcher imports it.
