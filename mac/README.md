# piScan Mac workspace

Mac owns: SSH/rsync import, offline reconstruction, Multi-Mapcher alignment, geometry fitting, and exports via existing openSkp + Three.js formats (see `../README.md` and `../machine-READMEs/README-MAC.md`).

## Status
Scaffold only. No real importer/reconstruction/export implementation yet. See `../docs/status-mac.md`.

## Local setup (planned)
- Use a Python venv **outside Dropbox** (e.g. `~/.venvs/piscan-mac`).
- Pin dependencies after verifying macOS arm64 + Python compatibility (note: system Python is 3.15.1; Open3D wheels may require an older supported Python).
- Rsync: Homebrew rsync 3.5.2 installed (`/opt/homebrew/bin/rsync`).

## Proposed commands (to implement; not working yet)
- `piscan import --host <user@host> --remote-root <path> --data-root <path> [--dry-run]`
- `piscan catalog --data-root <path>`
- `piscan reconstruct --session <uuid>`
- `piscan align --site <uuid> [--sessions <uuid,...>]`
- `piscan review --run <uuid>`
- `piscan approve --run <uuid>`
- `piscan export --site <uuid> --version <id>`

## Safety rules
- Mac initiates transfers; no `--delete`; never overwrite a valid completed scan.
- Validate manifest hashes (`shasum -a 256 -c manifest.sha256`) before promoting imports.
- Notes/attachments are mutable: never silently overwrite local edits.
- No SketchUp Desktop / Ruby. openSkp integration must be located/reused (currently unresolved).
