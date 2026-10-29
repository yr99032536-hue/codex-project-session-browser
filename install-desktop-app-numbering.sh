#!/usr/bin/env bash
set -euo pipefail

source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
root_dir="$HOME/.local/share/codex-desktop-numbering"
config_dir="$HOME/.config/codex-project-session-browser"
mkdir -p "$root_dir/manager" "$root_dir/backups" "$config_dir" "$HOME/.config/systemd/user" "$HOME/.local/bin" "$HOME/.local/share/applications"
chmod 700 "$root_dir" "$root_dir/manager" "$root_dir/backups"

for name in desktop_numbering.py desktop_snapshot_cache.py desktop_ordering.py desktop_renderer_index.py desktop_numeric_sort.mjs desktop_lab.py desktop_deployment.py desktop_real_project_test.py desktop_app_manager.py desktop_numbering_host.cjs desktop_numbering_verifier.cjs; do
    install -m 600 "$source_dir/manager/$name" "$root_dir/manager/$name"
done

python3 - "$config_dir" <<'PY'
import os,re,sys
from pathlib import Path
directory=Path(sys.argv[1])
settings={line.partition('=')[0]:line.partition('=')[2] for line in (directory/'desktop-numbering.env').read_text().splitlines() if '=' in line}
caller=settings.get('CALLER_THREAD_ID','')
if not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',caller):raise SystemExit('Existing numbering caller identity is invalid')
environment=directory/'desktop-app-numbering.env'
with environment.open('w') as handle:
 os.chmod(environment,0o600)
 for name,value in {'CALLER_THREAD_ID':caller,'DISPLAY':os.environ.get('DISPLAY',':0'),'XAUTHORITY':os.environ.get('XAUTHORITY','/run/user/1000/gdm/Xauthority')}.items():
  if '\n' in value or '"' in value:raise SystemExit('Unexpected environment value')
  handle.write(f'{name}="{value}"\n')
PY

for name in codex-desktop-numbering-index.service codex-desktop-numbering-reconcile.service codex-desktop-numbering-reconcile.path codex-desktop-numbering-reconcile.timer; do
    install -m 644 "$source_dir/systemd/$name" "$HOME/.config/systemd/user/$name"
done

cat > "$HOME/.local/bin/chatgpt" <<EOF
#!/bin/sh
exec /usr/bin/python3 "$root_dir/manager/desktop_app_manager.py" launch "\$@"
EOF
chmod 700 "$HOME/.local/bin/chatgpt"

if [[ -e "$HOME/.local/share/applications/chatgpt.desktop" && ! -e "$root_dir/backups/chatgpt.desktop" ]]; then
    cp -a "$HOME/.local/share/applications/chatgpt.desktop" "$root_dir/backups/chatgpt.desktop"
fi
python3 - "$HOME/.local/share/applications/chatgpt.desktop" "$HOME/.local/bin/chatgpt" <<'PY'
from pathlib import Path
import sys
original=Path('/usr/share/applications/chatgpt.desktop').read_text()
Path(sys.argv[1]).write_text('\n'.join(f'Exec="{sys.argv[2]}" %U' if line.startswith('Exec=') else line for line in original.splitlines())+'\n')
PY

systemctl --user daemon-reload
systemctl --user enable --now codex-desktop-numbering-index.service
systemctl --user enable --now codex-desktop-numbering-reconcile.path codex-desktop-numbering-reconcile.timer
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$HOME/.local/share/applications"
fi
printf '%s\n' 'Desktop numbering launcher and update recovery installed. Running app processes were not restarted.'
