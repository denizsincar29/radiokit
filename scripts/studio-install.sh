#!/bin/bash
# Install the studio side: PipeWire mix + silence gate + user unit.
# Run on the machine that has the audio interface.
#   ./studio-install.sh --left <capture port> --right <capture port> \
#                       --harbor "icecast://source:PASS@host:18005/live"
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LEFT=""; RIGHT=""; HARBOR=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --left) LEFT="$2"; shift 2;;
    --right) RIGHT="$2"; shift 2;;
    --harbor) HARBOR="$2"; shift 2;;
    *) echo "unknown arg: $1"; exit 1;;
  esac
done
[[ -n "$LEFT" && -n "$RIGHT" && -n "$HARBOR" ]] || {
  echo "usage: $0 --left <port> --right <port> --harbor <icecast source url>"; exit 1; }

mkdir -p "$HOME/.config/radiokit" "$HOME/.local/bin" "$HOME/.config/systemd/user"

python3 - "$LEFT" "$RIGHT" "$HARBOR" <<'PY'
import json, os, sys
left, right, harbor = sys.argv[1:4]
cfg = {"sink": "radio_mix", "left": left, "right": right,
       "source": "radio_mix.monitor", "harbor": harbor,
       "on_db": -50, "off_db": -55, "attack": 0.3, "release": 30}
p = os.path.expanduser("~/.config/radiokit/studio.json")
open(p, "w").write(json.dumps(cfg, indent=1))
os.chmod(p, 0o600)
print("wrote", p)
PY

install -m755 "$ROOT/templates/studio/radio_gate.py.tmpl" "$HOME/.local/bin/radiokit-gate"
install -m755 "$ROOT/templates/studio/radiokit-mix-setup.sh.tmpl" "$HOME/.local/bin/radiokit-mix-setup"
install -m755 "$ROOT/templates/studio/radiokit-level.tmpl" "$HOME/.local/bin/radiokit-level"
install -m644 "$ROOT/templates/studio/radio-live.service.tmpl" "$HOME/.config/systemd/user/radio-live.service"

systemctl --user daemon-reload
systemctl --user enable radio-live.service >/dev/null 2>&1 || true

echo "Installed. Start the studio feed with: systemctl --user start radio-live.service"
echo "Meter the input with: ~/.local/bin/radiokit-level"
