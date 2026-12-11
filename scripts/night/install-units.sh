#!/usr/bin/env bash
# Install or update the night run's and the day worker's timers and the memory service on Linux (systemd user units).
# Safe to run again; it restarts the service, so a code change takes effect.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p ~/.config/systemd/user
cp "$here/memory-night.service" "$here/memory-night.timer" "$here/memory-worker.service" "$here/memory-worker.timer" "$here/memory-service.service" ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now memory-night.timer memory-worker.timer
systemctl --user enable memory-service.service
systemctl --user restart memory-service.service  # starts it, or restarts it on new code
systemctl --user list-timers memory-night.timer memory-worker.timer
systemctl --user --no-pager status memory-service.service | head -3
