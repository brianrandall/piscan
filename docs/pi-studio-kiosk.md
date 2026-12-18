# Pi-native studio UI, project mirror and touchscreen kiosk

_Tested on the Pi 5 with the 1024×600 HDMI touchscreen (2026-12-17)._

## What runs where

- **Mac (authoritative):** continues capture import, Point-LIO, site fitting,
  HouseCapture import and exports under `app/projects/`.
- **`piscan-web.service` on the Pi:** runs the shared Mac web UI natively from
  the Pi venv (`python3 -m piscan_pi.studio --data-root
  /home/brain/piscan-studio-data --port 5199 --kiosk --read-only`). Bound to
  loopback only. Reads a **published read-only mirror** of Mac project state.
  All mutating web POSTs return 403; write UI controls are hidden.
- **Mac publish agent (`com.piscan.publish`):**
  `mac/scripts/publish-loop.sh` calls `mac/scripts/publish-to-pi.sh` every 10 s
  (rsync over the existing `piscan` SSH host into
  `/home/brain/piscan-studio-data/projects/`). First copy was ~619 MB / ~2 min;
  later copies are incremental. Mac data root is never modified.
- **Pi capture service (`piscan-pi`, port 8787):** unchanged capture UI/API.
  The studio's **Capture** kiosk button opens it in a full-screen local iframe;
  **Studio** returns to the studio.
- **Kiosk launcher (`pi/scripts/piscan-kiosk`):** starts Chromium 156 kiosk
  on `http://127.0.0.1:5199/?kiosk=1` after waiting for studio health.
  `~/.config/autostart/piscan-kiosk.desktop` starts it on desktop login/boot;
  `~/Desktop/piscan.desktop` reopens it from the Pi OS desktop.
- **Desktop exit:** the always-visible bottom-right compact dock shows
  **Capture** and **⌂ Desktop**. Desktop posts `/api/kiosk/desktop` on loopback
  (non-local Host/Origin rejected); the server writes
  `~/.local/state/piscan-kiosk/close.request`, the launcher terminates its own
  Chromium process and exits, revealing the labwc desktop. The launcher does
  not auto-respawn until the desktop icon is used or the next login/reboot.

## Install / update

On the Pi checkout (`~/Documents/piScan`, synced from Mac):

```sh
bash pi/kiosk/install.sh
```

This installs `piscan-web.service`, autostart `.desktop`, application entry
and desktop icon (no SSH/Tailscale/RustDesk/network changes). On the Mac:

```sh
sed -e "s|@ROOT@|$PWD|g" -e "s|@HOME@|$HOME|g" \
  mac/launchd/com.piscan.publish.plist.in \
  > ~/Library/LaunchAgents/com.piscan.publish.plist
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/com.piscan.publish.plist
```

Manual one-shot publish: `mac/scripts/publish-to-pi.sh`.

## Checks

```sh
# on Pi
curl -s http://127.0.0.1:5199/api/health   # kiosk:true, read_only:true, projects
systemctl status piscan-web piscan-pi
# on Mac
launchctl print "gui/$(id -u)/com.piscan.publish"
```

## Tested

- Pi `piscan-web` serves 18 mirrored projects; `/api/health` reports kiosk and
  read-only; `/api/projects` matches the Mac store.
- Kiosk Chromium renders the home screen, the real kitchen 3D model with
  WebGL on Pi 5 GPU, and fits the 1024×600 touchscreen (responsive CSS).
- Desktop button closes Chromium and shows the Pi OS desktop; clicking/launching
  the desktop icon opens the studio again (`gio launch ~/Desktop/piscan.desktop`).
- Full reboot brings up `piscan-pi`, `piscan-web`, LightDM/labwc and the kiosk
  automatically.
- Read-only mirror rejects project mutations (403), while kiosk desktop control
  works and rejects non-loopback Host.

## Touch controls (2026-12-17)

- Pi capture UI: replaced the tiny raw-frame range slider with four large
  `-10 / -1 / +1 / +10` step buttons plus `All frames` (48 px high) and a clear
  `frame N / total` label. Session and project-picker lists have large ▲/▼
  touch scroll rails (tap pages; hold repeats; disabled at ends) in place of
  tiny scrollbar dragging. List cue cards have 56–72 px minimum heights and
  `touch-action: manipulation`.
- Shared studio sidebar also has ▲/▼ scroll buttons on small/coarse screens.

## Multi-touch and on-screen keyboard (2026-12-17)

- Hardware: QDTECH/MPI7002 touchscreen is **5-point multi-touch** (`ABS_MT_SLOT`
  0–4, MT X/Y 1024×600, `hid-multitouch`).
- labwc config: Pi OS `autotouch` had written `mouseEmulation="yes"` and
  `mapToOutput="NOOP-1"`, collapsing all touch to one mouse pointer. Changed
  `~/.config/labwc/rc.xml` (backup `rc.xml.before-multitouch-20261217`) to
  `mapToOutput="HDMI-A-2"` and `mouseEmulation="no"`.
- Chromium kiosk adds `--touch-events=enabled`; viewers handle explicit
  `touchstart/touchmove/touchend` for one-finger orbit, two-finger slide pan and
  pinch zoom (mouse pointer path remains for desktop).
- **Built-in keyboard:** `touch-keyboard.js` (shared copy in `mac/piscan/ui/`
  and `pi/piscan_pi/ui/`) is a large HTML on-screen keyboard inserted into the
  active modal `<dialog>` when an input lives there (otherwise into `body`), so
  touches reach its keys above the dialog top layer and inside the capture
  iframe. While open it lifts the dialog above the keyboard so fields and
  buttons remain reachable. It appears for focused text/number/search inputs on
  touch-capable non-handheld browsers (Pi kiosk), with letters/123 symbols,
  shift, backspace, space, enter/done and hide; dismisses on outside touch,
  Enter/hide, Escape or window blur. Squeekboard remains untouched for the
  normal desktop.
- Confirmed on hardware by user (2026-12-17): two-finger pan/pinch, one-finger
  orbit, buttons/taps, keyboard show/edit/outside-dismiss, and scan
  start/stop all work on the touchscreen.
- Desktop icon double-tap is not interpreted reliably by PCManFM under native
  Wayland touch; tap-and-hold → Open works.

## Limits / next

- Mirror is read-only: uploads, HouseCapture import, site refits, section
  exports and inbox scans must be done in the Mac app; changes publish back on
  the next 10 s cycle. No bidirectional queue yet.
- Tailscale Serve on the Pi still proxies the Pi capture UI on `8787`; switching
  tailnet `/` to `5199` was not changed in this step.
- Capture is an iframe of the existing Pi capture UI, not yet merged controls.
- Mirror currently includes full project payloads (~619 MB); later prune raw
  payloads that are already canonical on the Pi / use SSD storage.
