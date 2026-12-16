# Field-readiness checklist (L2 site visit)

_Updated 2026-12-16. Hardware-dependent items stay **untested** until run on
the physical Unitree L2; do not mark them complete from simulation alone._

| # | Item | Status | Notes / next |
| --- | --- | --- | --- |
| 1 | Real L2 Ethernet / packets / CRC / timestamps / point timing / IMU / loss | **Partially hardware-tested (2026-12-16)** | Link up 100 Mbps; sensor UDP `6101->6201` to `192.168.1.2` (~216 point packets/s, 1044-byte type 102) confirmed; payload-only CRC fixed in decoder; scoped `rdguard` allow rule for `eth0`/`192.168.1.62`/UDP 6201; standby stop works. Real point decode verified after power-cycle (1.5 s: 324 packets, 91 412 kept points, 0 CRC/malformed/0 gaps, monotonic hardware timestamps, layout 1020), standby stop verified. IMU enabled via sensor work-mode command + power cycle; real stream now carries point (1020 layout, type 102) + IMU (80-byte type 104) together (IMU ~244 Hz, plausible values). Sensor sometimes coalesces IMU+point frames in one 1124-byte UDP datagram (14/691) — splitter fixed/tested; independent 10-bit point/IMU sequence wrap handled; parser CRC payload-only fixed. Pi config default source is now live. Pi UI New scan now wakes L2 spin and runs a 60 s warmup countdown before recording; stop/abort sends standby; real start→first point measured at 24.7 s, standby stops RX. Still to test: real captured session + auto Point-LIO round-trip, sustained capture/loss, thermal/power-cut. |
| 2 | Failed capture must keep staged frames and raw packets | **Fixed, tested synthetic/loopback** | Finalize failure preserves `.in-progress/<folder>/raw/{frames,packets}.bin` + `PRESERVE.txt`, error names path. Never auto-deletes; only explicit Discard/`abort` deletes. Test on Pi with real sensor + simulated full disk if possible. |
| 3 | Native Pi packet log -> offline Point-LIO on Mac | **Implemented, synthetic-tested; real L2 pending** | Committed `mac/lio/` (pinned Point-LIO `18ed5976…` Dockerfile, `packet_to_bag.py`, L2 config/launch) + `piscan lio reconstruct` orchestration and `mac/lio/README.md`. Verified end-to-end in Docker on a synthetic 45-scan/243k-point packet log (Point-LIO tracked 2.0 m motion; derived session passes `piscan verify`; site.json/glb built; raw packets hash-unchanged). Run on a real capture with `piscan lio reconstruct --data-root … --session <folder>`. |
| 4 | Point-LIO / compatible LIO natively on Pi 5 | **Not started** | Must preserve Raspberry Pi OS, SSH/Tailscale; no reflash. Requires on-Pi build or lighter backend + performance check; do not disrupt existing services. |
| 5 | Live registered cumulative map + tracking health/coverage/trajectory on 1024x600 | **Not built** | Existing Pi UI shows raw/unregistered stacked preview honestly; never label sensor-frame accumulation as registered. Needs live LIO poses + map integration. |
| 6 | Full quaternion pose + motion compensation (contract v2) | **Not built** | `piscan-frames-v1` stores `(x,y,z,yaw)`; quaternion requires coordinated contract change, compatibility with existing recordings, and LIO integration. |
| 7 | Handheld/tripod mobile scanning (pitch/roll, stationary init, stops, uneven terrain) | **Partially supported by capture; LIO unproven** | Recorder accepts arbitrary stops and `SIGTERM` saves; orientation/pitch/roll only representable in v2. Test physically with L2/LIO. |
| 8 | Storage, power-cut recovery, thermal, 30 min sustained capture | **Not tested on hardware** | Check `df -h` (SD card no SSD yet), free-space guard, run 30+ min live capture, watch `vcgencmd measure_temp`/`get_throttled`, kill power and verify `.in-progress`/`PRESERVE` and recoverability. |
| 9 | Large-redwood fitting limits / measured-vs-inferred | **Fixed, synthetic-tested** | Max radius 3 m, height 30 m, auto base radius 2 m (CLI flags), 3 cm slice tolerance; 2.7 m diameter test passes; platform 10 cm above last slice is inferred. Real redwood data still needed. |
| 10 | Real closed-loop walk + independent tape measurements | **Field test pending** | Use redwood/known baseline; record with raw packet log; compare reconstructed geometry vs tape. |

## Immediate field-safety rules

- Raw capture is independent of live mapping. If LIO/mapping fails, keep raw
  packets (`raw/packets.bin`) and frames; show an explicit tracking/live-map
  warning. Do not claim a registered map from unposed sensor frames.
- Never delete or overwrite a staged/failed capture automatically. On error,
  preserve `.in-progress/<folder>/` and copy/recover bytes off the Pi before any
  retry.
- Do not reflash/replace Raspberry Pi OS or alter SSH/Tailscale/RustDesk/network
  settings to install anything.
- For tomorrow's hardware test, start with a short 30–60 s live capture on
  Ethernet with `sensor-net.sh` ready state; verify packet log decode before a
  full walk. Only then run a full 30-minute capture and closed-loop walk.
