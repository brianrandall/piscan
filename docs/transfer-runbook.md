# Mac ↔ Pi transfer runbook

Working, tested pipeline for getting a finished scan off the Pi and into the Mac
data root. Mac initiates, nothing is deleted, and a session only lands in
`scans/` after full verification.

**Verified 2026-12-09** with the synthetic fixture: Mac → Pi → Mac, hashes
checked, second import reported `UNCHANGED`.

## Environment (actual)

| | Mac | Pi |
| --- | --- | --- |
| Host | `brianmacm1` | `raspberrypi` (192.168.50.211 / 100.68.158.84) |
| Login | `brianrandall` | `brain` (sudo passwordless) |
| SSH | `Host piscan` in `~/.ssh/config`, key `~/.ssh/piscan_ed25519` | sshd behind Tailscale **check mode** |
| rsync | 3.5.2 (`/opt/homebrew/bin/rsync`) | 3.5.0 (preinstalled) |
| Repo | `~/Dropbox/PROJECTS/piScan` (authoritative) | `~/Documents/piScan` (run-only) |
| Data root | `~/Dropbox/PROJECTS/piScan/app` | `~/piscan-test-data` (SD card; SSD later) |

Notes:

- The Pi's LAN port 22 is filtered. SSH and rsync work over Tailscale; the ACL
  uses check mode, so the first connection in a session window prints
  `https://login.tailscale.com/a/...` for approval.
- The Pi has no GitHub deploy key, so source goes Mac → Pi with
  `mac/scripts/sync-to-pi.sh`. The Pi never authors or pushes code.

## 0. One-time setup (done)

```bash
# Mac: key + host alias exist
grep -A4 '^Host piscan$' ~/.ssh/config
# Pi: repo snapshot and local config exist
ssh piscan 'cd ~/Documents/piScan && git log --oneline -1 && ls pi/config.toml'
```

If the Tailscale check expires, run any `ssh piscan` command, open the printed
URL, approve, and the session continues.

## 1. Push source changes to the Pi

```bash
mac/scripts/sync-to-pi.sh              # no --delete; refuses a dirty Pi checkout
mac/scripts/sync-to-pi.sh --dry-run    # preview
```

## 2. Check the Pi data root

```bash
ssh piscan 'python3 ~/Documents/piScan/pi/scripts/list-completed.py \
  --data-root ~/piscan-test-data --complete --json'
```

The script prints JSON and never shell-expands folder names, so odd scan names
cannot inject commands.

### 2a. Record a session on the Pi (synthetic/replay, no sensor yet)

```bash
ssh piscan '~/.venvs/piscan/bin/piscan-pi config'
ssh piscan '~/.venvs/piscan/bin/piscan-pi record \
  --name "Avi Redwood - Pi synthetic run" \
  --frames 40 --points 250 --rate 10 --json'
```

The data root and default source come from `pi/config.toml`; a CLI flag wins.

Check a session before transfer (same rules the Mac enforces):

```bash
ssh piscan '~/.venvs/piscan/bin/piscan-pi verify ~/piscan-test-data/scans/<folder>'
```

Or drive recording over the loopback API (from the Pi itself):

```bash
ssh piscan '~/.venvs/piscan/bin/piscan-pi serve --port 8787'
curl -s localhost:8787/health
curl -s -X POST localhost:8787/sessions \
  -d '{"name": "Avi Redwood - api run", "frames": 20}'
```

### 2b. Open the touch UI

The UI is served by the same process. From the Mac, forward the port:

```bash
ssh -N -f -L 8787:127.0.0.1:8787 piscan   # then http://127.0.0.1:8787/
```

From an iPad (approved), it is exposed over the tailnet:

**https://raspberrypi.tail02ee1d.ts.net/**

```bash
ssh piscan 'sudo tailscale serve --bg 8787'   # (already done)
ssh piscan 'tailscale serve status'
ssh piscan 'sudo tailscale serve --https=443 off'   # to disable
```

`tailscale serve` keeps the Python listener on loopback and terminates TLS with
a real certificate, so the API is unreachable except through the tailnet.

### 2c. The capture service

`piscan-pi serve` runs as a systemd unit, so it survives logout and reboot:

```bash
ssh piscan 'systemctl status piscan-pi --no-pager'
ssh piscan 'journalctl -u piscan-pi -n 50'
cd ~/Documents/piScan && ./pi/scripts/install-service.sh --check
```

Reinstall after changing `pi/config.toml` (the unit bakes in the data root):

```bash
cd ~/Documents/piScan && ./pi/scripts/install-service.sh
```
To rehearse with an existing payload instead of synthetic points:

```bash
ssh piscan '~/.venvs/piscan/bin/piscan-pi record \
  --name "Avi Redwood - replayed" \
  --replay-from ~/piscan-test-data/scans/<folder> \
  --max-frames 20 --repeat 2 --json'
```

Sessions land in `<data-root>/scans/<slug>--<uuid8>/` only after a single
atomic rename; `COMPLETE` is written last. Reuse `--site-id` to group scans of
the same site. The raw payload is `raw/frames.bin` (`piscan-frames-v1`), and it
is hashed into both `metadata.raw_files` and `manifest.sha256`.

## 2d. First light with the L2 (not yet done — hardware not connected)

The Pi's Wi-Fi carries SSH/Tailscale; Ethernet is the sensor link. Nothing here
has been run against a real sensor yet.

```bash
# 1. Sensor link: report first, apply only when you are at the machine
cd ~/Documents/piScan
./pi/scripts/sensor-net.sh --check     # eth0 down / no address today
./pi/scripts/sensor-net.sh --plan      # show the exact nmcli command
./pi/scripts/sensor-net.sh --apply     # static 192.168.1.2/24, no gateway

# 2. Listen and record. Ctrl-C is Stop & Save.
ssh piscan '~/.venvs/piscan/bin/piscan-pi capture \
  --name "Avi Redwood - first light" --source live --duration 20 --json'

# 3. Verify what landed, then re-decode it from the saved packets
ssh piscan '~/.venvs/piscan/bin/piscan-pi verify ~/piscan-test-data/scans/<folder>'
ssh piscan '~/.venvs/piscan/bin/piscan-pi decode ~/piscan-test-data/scans/<folder> --json'
```

If the capture fails with `no L2 packets on 192.168.1.2:6201`, the sensor is not
sending: check the cable/link LEDs, that the host address is `192.168.1.2/24` on
that interface, and whether the firmware leaves the lidar in standby (the SDK's
examples send a start command; we deliberately do not).

Every live session keeps `raw/packets.bin` — the verbatim datagrams. If the
decoded points look wrong, fix the decoder and run `piscan-pi decode` again; the
scan does not need repeating.

## 3. Pull a completed session

```bash
piscan import --data-root ~/Dropbox/PROJECTS/piScan/app \
  --host piscan \
  --remote-root /home/brain/piscan-test-data \
  --scan <session-folder> \
  --json
```

What happens:

1. `ssh ... test -f <remote>/scans/<folder>/COMPLETE` (refuses anything not finalized).
2. `rsync -a --protect-args` into `<data-root>/.incoming/` (no `--delete`).
3. Verify: schema, `COMPLETE`, manifest coverage/order, all hashes, and the
   `metadata.raw_files ↔ manifest ↔ disk` cross-check.
4. Promote atomically to `scans/<slug>--<uuid8>/`.
5. On failure, quarantine under `.quarantine/<name>-<utc>/` with `REPORT.txt`.
   The Pi source is never touched.

### 3a. Pull everything new (one pass)

```bash
piscan pull --data-root ~/Dropbox/PROJECTS/piScan/app \
  --host piscan --remote-root /home/brain/piscan-test-data
```

`pull` runs `list-completed.py --complete --json` over SSH, diffs the answer
against `scans/` (by `session_id`, then folder name), imports each new session
through the same staging/verify/quarantine path, and rebuilds the catalog only
when something was imported. `--dry-run` lists what it would do;
`--retry-quarantined` clears a remembered failure.

A session that fails verification is recorded in `<data-root>/.pull-state.json`
so `watch` does not rsync and quarantine it on every poll. Fix the cause, then
re-try it explicitly.

### 3b. Watch in the background (launchd)

```bash
mac/scripts/install-agent.sh --remote-root /home/brain/piscan-test-data
mac/scripts/install-agent.sh --check
mac/scripts/install-agent.sh --uninstall
tail -f ~/Library/Logs/piScan/watch.log
```

The agent runs `piscan watch` as the logged-in user: a poll every 15 s, backing
off to 120 s while the Pi is unreachable, and a catalog rebuild after each new
import. It is a per-user LaunchAgent — no root daemon, no listener, and no
change on the Pi. While the Mac is asleep or logged out, sessions simply wait on
the Pi and are pulled on wake.

## 4. Build the project catalog

```bash
piscan catalog --data-root ~/Dropbox/PROJECTS/piScan/app          # writes projects/<slug>--<uuid8>/project.json
piscan catalog --data-root ~/Dropbox/PROJECTS/piScan/app --check  # report drift only
```

Each imported scan lands inside its project:
`~/Dropbox/PROJECTS/piScan/app/projects/<slug>--<uuid8>/scans/<session>/`. A project is the set
of scans sharing one `site_id`.

If you have an older data root with flat `scans/` and a `sites/` tree:

```bash
piscan migrate --data-root ~/Dropbox/PROJECTS/piScan/app --dry-run   # show the plan
piscan migrate --data-root ~/Dropbox/PROJECTS/piScan/app             # rename into projects/
```

It only renames on the same filesystem, never overwrites a destination, and
verifies every session after the move. Stop `piscan watch` first
(`mac/scripts/install-agent.sh --uninstall` or `launchctl bootout`) so a poll
cannot race the move, then reinstall it.

## 5. Pipeline smoke test (already run)

```bash
rsync -a contracts/fixtures/session-synthetic/ \
  piscan:~/piscan-test-data/scans/session-synthetic--a1b2c3d4/

piscan import --data-root ~/Dropbox/PROJECTS/piScan/app --host piscan \
  --remote-root /home/brain/piscan-test-data --scan session-synthetic--a1b2c3d4

piscan catalog --data-root ~/Dropbox/PROJECTS/piScan/app
```

Re-run the import: it must print `UNCHANGED` and leave exactly one scan folder.

## Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| `Tailscale SSH requires an additional check` | Open the printed `https://login.tailscale.com/a/...` URL in a browser and approve. |
| `ssh: connect ... port 22: Operation timed out` to 192.168.50.211 | Expected: LAN SSH is filtered. Use the `piscan` alias (Tailscale). |
| `ERROR ssh to ... failed: ...` | Check mode expired or wrong account. Run `ssh piscan` interactively and approve. |
| `rsync: --protect-args: unknown option` | `/usr/bin/rsync` (openrsync) was used. Pass `--rsync-bin /opt/homebrew/bin/rsync`. |
| `remote session is missing COMPLETE` | Scan still recording / finalize did not run. Do not import in-progress sessions. |
| `QUARANTINED ... hash mismatch` | Transfer corruption or the source changed after finalization. Re-pull; never hand-edit a completed session. |
| `refusing to sync: Pi checkout has uncommitted changes` | Something edited the Pi copy. Inspect with `ssh piscan 'git -C Documents/piScan status'`; sync with `--force` only after review. |
| `unreachable ... retry in 30s` in the watcher log | The Pi is off/asleep or Tailscale is down. Safe: sessions stay on the Pi and are pulled when it returns. |
| The Mac is not importing anything | `mac/scripts/install-agent.sh --check`; tail `~/Library/Logs/piScan/watch.log`; or run `piscan pull ... --dry-run` by hand. |
