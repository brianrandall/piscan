# Mac ↔ Pi transfer runbook

This is the working pipeline for getting a finished scan off the Pi and into the
Mac data root. It is deliberately narrow: Mac initiates, nothing is deleted,
and a session only lands in `scans/` after full verification.

## 0. One-time prerequisites

**Mac**

```bash
# Homebrew rsync (3.x); macOS ships openrsync 2.6.9 which is not used
/opt/homebrew/bin/rsync --version | head -1
command -v rsync          # should resolve to /opt/homebrew/bin/rsync
```

**Tailnet / SSH**

```bash
tailscale status | grep -i raspberry
ssh <user>@raspberrypi    # accept the host key once, interactively
```

Known tailnet node at the time of writing: `raspberrypi` (`100.68.158.84`).
The account name is whatever you use on the Pi (the config example suggests
`scanner`). No port forwarding or public listener is needed.

**Pi**

```bash
# get the repo onto the Pi (pick one)
git clone git@github.com:brianrandall/piscan.git ~/piScan   # if the Pi has GitHub SSH access
# or, from the Mac (Mac-initiated, no --delete):
# rsync -a --exclude .git --exclude '.venv' ./ <user>@raspberrypi:~/piScan/

cd ~/piScan
pi/scripts/install-rsync.sh          # idempotent; installs rsync if < 3.1
pi/scripts/install-rsync.sh --check
rsync --version | head -1
```

## 1. Make sure the Pi has a data root

For bench work the documented test root is `~/piscan-test-data`; in the field
it is `/mnt/piscan-data` on the SSD.

```bash
mkdir -p ~/piscan-test-data/{scans,sites}
python3 ~/piScan/pi/scripts/list-completed.py \
  --data-root ~/piscan-test-data --complete --json
```

## 2. List what is ready (safe over SSH)

```bash
ssh <user>@raspberrypi \
  'python3 ~/piScan/pi/scripts/list-completed.py --data-root ~/piscan-test-data --complete --json'
```

The script prints JSON and never shell-expands folder names, so odd scan names
cannot inject commands.

## 3. Pull a completed session

```bash
piscan import --data-root ~/piScan-data \
  --host <user>@raspberrypi \
  --remote-root ~/piscan-test-data \
  --scan <session-folder> \
  --json
```

What happens:

1. `ssh ... test -f <remote>/scans/<folder>/COMPLETE` (preflight; refuses
   anything not finalized).
2. `rsync -a --protect-args` into `<data-root>/.incoming/` (no `--delete`).
3. Verify: schema, `COMPLETE`, manifest coverage/order, all hashes, and the
   `metadata.raw_files ↔ manifest ↔ disk` cross-check.
4. Promote atomically to `scans/<slug>--<uuid8>/`.
5. On any failure, move the copy to `.quarantine/<name>-<utc>/` with a
   `REPORT.txt`. The Pi source is never touched.

## 4. Build the site catalog

```bash
piscan catalog --data-root ~/piScan-data          # writes sites/<slug>--<uuid8>/site.json
piscan catalog --data-root ~/piScan-data --check  # report drift only
```

## 5. Pipeline smoke test without hardware

Copy the committed synthetic session to the Pi and pull it back:

```bash
rsync -a contracts/fixtures/session-synthetic/ \
  <user>@raspberrypi:~/piscan-test-data/scans/session-synthetic--a1b2c3d4/

piscan import --data-root ~/piScan-data \
  --host <user>@raspberrypi --remote-root ~/piscan-test-data \
  --scan session-synthetic--a1b2c3d4

piscan verify ~/piScan-data/scans/*--a1b2c3d4
```

Re-running the import must print `UNCHANGED` (idempotent) and leave exactly one
scan folder.

## Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| `ERROR ssh to ... failed: ...` | Host key not accepted or wrong user. Run `ssh <user>@host` interactively once. |
| `rsync: --protect-args: unknown option` | `/usr/bin/rsync` (openrsync) is being used. Pass `--rsync-bin /opt/homebrew/bin/rsync` or fix PATH. |
| `remote session is missing COMPLETE` | Scan still recording / finalize step did not run. Do not import in-progress sessions. |
| `QUARANTINED ... hash mismatch` | Transfer corruption or the source changed after finalization. Re-pull; never hand-edit a completed session. |
| `manifest lists a file that is absent or mutable` | The Pi wrote a mutable file into `manifest.sha256` (bug in finalizer) or copied stray files. |
