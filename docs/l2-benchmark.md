# L2 throughput: is the Python path fast enough?

**Date:** 2026-12-09 · **Hardware:** Raspberry Pi 5 (4 cores) · **Answer: yes,
by roughly 20×.** No need for the C++ SDK on the hot path.

This measures *speed*, not protocol correctness. No L2 has been connected yet;
the wire layout is still a reading of the vendor's headers.

## Where the numbers come from

The vendor publishes real L2 recordings with already-decoded point clouds:

| Dataset | Size | Duration | Cloud messages | Points | Rate |
| --- | --- | --- | --- | --- | --- |
| `L2 Indoor Point Cloud Data.bag` | 520 MB | 234.9 s | 2 807 | 1.27 M (20 s slice) | 11.95 Hz |
| `L2 Park Point Cloud Data.bag` | 554 MB | 333.4 s | 3 985 | **16.13 M** (full) | 12.0 Hz |

From the indoor bag: **~63 000 points/s** and IMU at **~496 Hz**. At 300 points
per packet that is **~211 point packets/s**, plus ~496 IMU packets/s — about
**707 datagrams/s**, or ~300 KB/s of raw payload.

The bag has no datagrams, so it cannot exercise the UDP decoder. Two things
were measured instead:

1. **Decode cost per packet**, using packets built from the decoder's own
   layout constants with realistic range distributions.
2. **End-to-end capture** — real UDP sockets, real packet log, real
   `frames.bin` — fed at exactly the bag's rate.

## Results on the Pi 5

`pi/scripts/bench-decode.py`:

| Mode | Load | Result | CPU |
| --- | --- | --- | --- |
| decode | 2 000 packets | 4 152 packets/s · 1.15 M points/s · 241 µs/packet | — |
| capture | **211 pkt/s (real rate)** | **4 220/4 220 frames, kept up** | **0.13 cores** |
| capture | 1 000 pkt/s (5× real) | 10 000/10 000 frames, kept up | 0.38 cores |
| capture | 3 000 pkt/s (14× real) | 15 848/30 000 frames, fell behind | 0.58 cores |

For comparison, the same decode benchmark on the Mac (M1 Pro) is 8 670
packets/s.

At 3 000 packets/s the harness itself is the limit, not the decoder: the sender
is a Python thread in the same process and CPU stayed at 0.58 cores. That is
well past any real L2 rate, so it was not chased further.

`vmstat` during the real-rate run showed the system 95–97 % idle.

## What else the real data proved

- A 20 s slice converted to a session: **239 clouds, 1 272 635 points,
  15.3 MB** raw. It verifies, imports into its project folder, and catalogs.
- Bounding box of that slice: 4.6 m × 29.4 m × 14.7 m — a plausible indoor
  corridor, not noise.
- The UI served it over the tailnet: 1 272 635 points listed, 200 000 sampled
  in **253 ms** on the Pi (131 ms on the Mac) and drawn in WebGL.
- Copying that session onto the Pi and letting the watcher run produced
  `13 on the Mac, nothing new` — dedupe by `session_id` works across the two
  layouts, and the Mac still holds exactly one copy.

## Disk and CPU budget for a real scan

| | Per second | Per 30 min |
| --- | --- | --- |
| Point packets (1 036 B × 211) | 219 KB | 394 MB |
| IMU packets (156 B × 496) | 77 KB | 139 MB |
| `frames.bin` (~12 B/point × 63 k) | 758 KB | 1.3 GB |
| **Total** | **~1.05 MB/s** | **~1.9 GB** |

So a 30-minute scan is roughly 2 GB with both the decoded frames and the
verbatim packets — cheap on the 128 GB card, trivial on the SSD that is still
to be bought. CPU at the real rate is ~13 % of one core, leaving the other
three for LIO when it lands.

## Viewer latency with a 16 M-point session

The full park scan (16 132 774 points, 194 MB) is the largest session so far.
Two things had to be fixed before it felt right, both in the Pi API:

| Problem | Before | After |
| --- | --- | --- |
| `GET /sessions` verified every session on every call (the UI polls it every 5 s) | ~0.36 s of hashing per poll, forever | **2.5 ms** (cached on the manifest's mtime+size) |
| The preview took the *first* 200k points — the first few seconds of a scan | park preview showed a fragment | samples the **whole** session by frame stride + seek: 390 ms cold, **2 ms** cached |

Measured on the Pi:

```
cold /sessions (all 14 sessions, incl. 194 MB)   0.357 s
warm /sessions                                  0.0025 s   (x140 faster)
cold /points  (200k of 16.1 M, 1.9 MB payload)   0.390 s
warm /points                                    0.002 s
```

In the browser, over the remote tailnet: project opens in ~2.5 s (0.7 s of that
is transferring the 1.9 MB sample), and orbiting is a steady **60 fps**
(avg 16.7 ms, p95 16.7 ms, max 16.8 ms over 180 frames). The viewer draws the
sampled 200k points, so session size stops mattering for frame rate.

## Reproduce

```bash
# on the Pi
cd ~/Documents/piScan
~/.venvs/piscan/bin/python pi/scripts/bench-decode.py decode --packets 2000
~/.venvs/piscan/bin/python pi/scripts/bench-decode.py capture --seconds 20 --rate 211

# real data into a session (needs `pip install rosbags`, pure Python)
curl -O 'https://oss-global-cdn.unitree.com/static/L2%20Indoor%20Point%20Cloud%20Data.bag'
/tmp/rosbagvenv/bin/python mac/scripts/bag-to-session.py \
  --bag L2_indoor.bag --seconds 20 --out /tmp/l2-session
piscan import --data-root ~/Dropbox/PROJECTS/piScan/app --session /tmp/l2-session/<folder>
```

## They are unregistered, by construction

Both sample projects look like blobs. That is correct and expected: the bag's
`/unilidar/cloud` messages are in `unilidar_lidar` — the **sensor** frame — so
each of the 3 985 revolutions is centred on the scanner. Stacking them without
poses draws every scan where the scanner wasn't. The viewer now labels this
explicitly (`unregistered preview — every scan stacked at the origin`) and
composes frames only when a session declares `frames.point_frame: sensor` *and*
carries poses. Real poses come from LIO; the bags are its input, not its output.

## Caveats

- The bag's clouds are **already decoded by the vendor**. Point *values* are
  real L2 output; our packet parser was not involved.
- The decode benchmark uses synthetic ranges with realistic statistics. Decode
  cost depends on `point_num`, not on the values, so this is fair for timing.
- IMU at 496 Hz is from the bag's message rate; a different firmware may differ.
- Nothing here validates CRC handling, packet loss or the payload-size question
  against a physical sensor. That still needs the sensor.
