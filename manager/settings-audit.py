#!/usr/bin/env python3
"""Read-only audit. Never prints credentials or rewrites user preferences."""
import json
import pathlib
import subprocess
import sys
import tomllib

home = pathlib.Path.home()
config_home = pathlib.Path(__import__('os').environ.get('CODEX_HOME', home / '.codex'))
config = tomllib.loads((config_home / 'config.toml').read_text())
runtime = sys.argv[1]
result = subprocess.run([runtime, 'features', 'list'], capture_output=True, text=True, timeout=20)
if result.returncode:
    raise SystemExit('settings audit: runtime could not load configuration')
known = {}
for line in result.stdout.splitlines():
    parts = line.split()
    if len(parts) >= 3:
        known[parts[0]] = ' '.join(parts[1:-1])
warnings = []
for name, value in config.get('features', {}).items():
    enabled = value.get('enabled', False) if isinstance(value, dict) else value
    if enabled and (name not in known or known[name] == 'removed'):
        warnings.append(f'feature {name}: unavailable/removed; review migration')
for path in [config_home / 'AGENTS.md', config_home / 'skills']:
    if not path.exists():
        warnings.append(f'missing {path.name}')
print(json.dumps({'config_parse': 'OK', 'runtime_config_load': 'OK',
                  'warnings': warnings}, ensure_ascii=False))
