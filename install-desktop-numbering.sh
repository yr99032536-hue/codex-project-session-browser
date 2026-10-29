#!/usr/bin/env bash
set -euo pipefail

source_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$HOME/.local/share/codex-project-picker"
managed="$HOME/.local/share/gjc-shared-session"
config="$HOME/.config/codex-project-session-browser"
unit_dir="$HOME/.config/systemd/user"
caller="${CODEX_THREAD_ID:-}"
if [[ -z "$caller" && -f "$config/desktop-numbering.env" ]]; then
  IFS='=' read -r key value < "$config/desktop-numbering.env"
  [[ "$key" != CALLER_THREAD_ID ]] || caller="$value"
fi
if [[ "${1:-}" == "--caller-thread-id" && $# == 2 ]]; then
  caller="$2"
elif (( $# != 0 )); then
  printf 'Usage: %s [--caller-thread-id UUID]\n' "$0" >&2
  exit 2
fi
[[ "$caller" =~ ^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$ ]] || {
  printf 'Provide an existing local Codex task UUID for the app tool caller context.\n' >&2
  exit 2
}
[[ -x "$managed/bun" && -f "$managed/runtime.json" && -f "$managed/shared-codex-route.ts" &&
   -f "$HOME/.gjc/catalogue-projects.json" ]] || {
  printf 'The existing managed GJC/Codex resume catalogue is required. No settings changed.\n' >&2
  exit 1
}
command -v python3 >/dev/null
command -v systemctl >/dev/null
mkdir -p "$root/manager" "$unit_dir" "$config"
chmod 700 "$config"
install -m 0644 "$source_root/manager/desktop_numbering.py" "$root/manager/desktop_numbering.py"
install -m 0644 "$source_root/manager/desktop_ordering.py" "$root/manager/desktop_ordering.py"
install -m 0644 "$source_root/manager/desktop_snapshot_cache.py" "$root/manager/desktop_snapshot_cache.py"
install -m 0644 "$source_root/manager/export-resume-numbering.ts" "$managed/export-resume-numbering.ts"
install -m 0644 "$source_root/systemd/codex-project-session-browser-desktop-numbering.service" "$unit_dir/"
umask 077
printf 'CALLER_THREAD_ID=%s\n' "$caller" > "$config/desktop-numbering.env"
systemctl --user disable --now codex-project-session-browser-numbering.service
systemctl --user daemon-reload
systemctl --user enable --now codex-project-session-browser-desktop-numbering.service
systemctl --user restart codex-project-session-browser-desktop-numbering.service
systemctl --user status codex-project-session-browser-desktop-numbering.service --no-pager
