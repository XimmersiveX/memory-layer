#!/usr/bin/env bash
# Install or update the night run's and the day worker's timers and the memory service on Linux (systemd user units).
# Safe to run again; it restarts the service, so a code change takes effect.
# The units run the code from this clone, wherever it is: each .service's WorkingDirectory is written with
# this clone's path (`%` doubled, as systemd reads it as a specifier); the files here keep a default.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
case "$repo" in *$'\n'*) echo "the clone's path has a line break; systemd can't use it" >&2; exit 1 ;; esac
units="$HOME/.config/systemd/user"
mkdir -p "$units"
wd="WorkingDirectory=${repo//%/%%}"
for f in memory-night.service memory-worker.service memory-service.service; do
  while IFS= read -r line || [ -n "$line" ]; do
    [[ $line == WorkingDirectory=* ]] && line=$wd
    printf '%s\n' "$line"
  done < "$here/$f" > "$units/$f.tmp"
  mv "$units/$f.tmp" "$units/$f"
done
cp "$here/memory-night.timer" "$here/memory-worker.timer" "$units/"
systemctl --user daemon-reload
systemctl --user enable --now memory-night.timer memory-worker.timer
systemctl --user enable memory-service.service
systemctl --user restart memory-service.service  # starts it, or restarts it on new code
systemctl --user list-timers memory-night.timer memory-worker.timer
systemctl --user --no-pager status memory-service.service | head -3
