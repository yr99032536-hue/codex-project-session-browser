#!/usr/bin/env bash
set -euo pipefail

manager="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="${CODEX_PROJECT_SESSION_BROWSER_ROOT:-$(dirname "$manager")}"
official_package="${CODEX_PROJECT_SESSION_BROWSER_OFFICIAL_PACKAGE:-$(npm root -g)/@openai/codex}"
version="$(node -p "JSON.parse(require('fs').readFileSync(process.argv[1], 'utf8')).version" "$official_package/package.json")"
current_version="$(cat "$root/current-version" 2>/dev/null || true)"
current="$root/bin/codex-current"
launcher="${CODEX_PROJECT_SESSION_BROWSER_LAUNCHER:-$HOME/.local/bin/codex}"
upstream="${CODEX_PROJECT_SESSION_BROWSER_UPSTREAM:-$HOME/.local/bin/codex-upstream}"
expected_patch_sha="$(sha256sum "$manager/project-browser.patch" | awk '{print $1}')"
status=0

check() {
  local label="$1"
  shift
  if "$@"; then
    printf '%s: OK\n' "$label"
  else
    printf '%s: FAILED\n' "$label" >&2
    status=1
  fi
}

check version test "$current_version" = "$version"
check public-launcher test "$(readlink -f "$launcher" 2>/dev/null || true)" = "$manager/dispatch.sh"
check upstream-launcher test -x "$upstream"
check runtime-launcher test -x "$current"

real_target="$(readlink -f "$current" 2>/dev/null || true)"
package_dir="$(dirname "$(dirname "$real_target")")"
installed_patch_sha="$(cat "$package_dir/project-browser-patch.sha256" 2>/dev/null || true)"

check patch test "$installed_patch_sha" = "$expected_patch_sha"
check codex test -x "$real_target"
check host test -x "$package_dir/bin/codex-code-mode-host"
check manifest test -f "$package_dir/codex-package.json"
check rg test -x "$package_dir/codex-path/rg"
check bwrap test -x "$package_dir/codex-resources/bwrap"

if [[ -x "$real_target" ]]; then
  binary_version="$("$real_target" --version 2>/dev/null || true)"
  check binary-version test "$binary_version" = "codex-cli $version"
  if [[ -f "$manager/settings-audit.py" ]]; then
    audit_python=""
    for candidate in python3.12 python3.11 python3; do
      if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import tomllib' >/dev/null 2>&1; then
        audit_python="$candidate"
        break
      fi
    done
    if [[ -n "$audit_python" ]]; then
      check settings "$audit_python" "$manager/settings-audit.py" "$real_target"
    else
      printf 'settings: FAILED (Python 3.11 or newer is required)\n' >&2
      status=1
    fi
  fi
fi

exit "$status"
