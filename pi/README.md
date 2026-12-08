# piScan Pi workspace

Pi owns: sensor ingestion, lossless recording, live cumulative LIO/SLAM preview, local API/UI, and session storage (see `../README.md` and `../machine-READMEs/README-PI.md`).

## Status
Scaffold only (created from Mac). Pi agent should inventory the actual Pi before installing/changing anything and must preserve existing OS/software/Tailscale/RustDesk.

## Safety rules
- Do not reflash OS or remove existing apps.
- Raw recording must never depend on UI/network.
- No silent data loss; degrade preview before recording.
- No GPS/camera in baseline. No public listeners.
