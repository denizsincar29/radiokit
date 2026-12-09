#!/bin/bash
# radiokit installer: render configs, create secrets, install systemd units.
set -euo pipefail

CFG="./config.toml"
HOME_OVERRIDE=""
UNITS=1
INSTALL_CLI=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --config) CFG="$2"; shift 2;;
    --home) HOME_OVERRIDE="$2"; shift 2;;
    --no-units) UNITS=0; shift;;
    --install-cli) INSTALL_CLI=1; shift;;
    *) echo "unknown arg: $1"; exit 1;;
  esac
done

[[ -f "$CFG" ]] || { echo "config not found: $CFG (copy config.example.toml)"; exit 1; }

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN_USER="${SUDO_USER:-$USER}"
RUN_GROUP="$(id -gn "$RUN_USER")"
USER_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
UV_BIN="$(command -v uv || echo "$USER_HOME/.local/bin/uv")"

HOME_DIR="$(python3 -c "import tomllib,sys;print(tomllib.load(open('$CFG','rb'))['paths']['home'])")"
[[ -n "$HOME_OVERRIDE" ]] && HOME_DIR="$HOME_OVERRIDE"

echo "== station home: $HOME_DIR"
mkdir -p "$HOME_DIR"/{etc,bin,log,library/fallback,server,web}

# --- secrets (never committed) ---------------------------------------------
if [[ ! -f "$HOME_DIR/etc/radio.env" ]]; then
  cat > "$HOME_DIR/etc/radio.env" <<EOF
ICECAST_SOURCE_PASSWORD=$(openssl rand -base64 24 | tr -d '/+=' | head -c 28)
ICECAST_RELAY_PASSWORD=$(openssl rand -base64 18 | tr -d '/+=' | head -c 20)
ICECAST_ADMIN_PASSWORD=$(openssl rand -base64 24 | tr -d '/+=' | head -c 28)
HARBOR_PASSWORD=$(openssl rand -base64 24 | tr -d '/+=' | head -c 28)
EOF
  chmod 600 "$HOME_DIR/etc/radio.env"
  echo "   wrote $HOME_DIR/etc/radio.env"
else
  echo "   kept existing etc/radio.env"
fi

CTL_TOKEN=$(openssl rand -base64 30 | tr -d '/+=' | head -c 36)
cat > "$HOME_DIR/etc/ctl.env" <<EOF
RADIO_CTL_TOKEN=$CTL_TOKEN
EOF
chmod 600 "$HOME_DIR/etc/ctl.env"

if [[ -n "${YA_MUSIC_TOKEN:-}" ]]; then
  printf 'YA_MUSIC_TOKEN=%s\n' "$YA_MUSIC_TOKEN" > "$HOME_DIR/etc/ym.env"
  chmod 600 "$HOME_DIR/etc/ym.env"
  echo "   wrote etc/ym.env from \$YA_MUSIC_TOKEN"
fi

set -a; . "$HOME_DIR/etc/radio.env"; set +a

# --- render configs --------------------------------------------------------
VALUES=$(python3 - "$CFG" "$HOME_DIR" "$RUN_USER" "$RUN_GROUP" "$USER_HOME" "$UV_BIN" "$CTL_TOKEN" <<'PY'
import json, sys, tomllib, pathlib
cfg_path, home, user, group, uhome, uv = sys.argv[1:7]
cfg = tomllib.loads(pathlib.Path(cfg_path).read_text())
st, po, pa, so = cfg.get("station", {}), cfg.get("ports", {}), cfg.get("paths", {}), cfg.get("studio", {})
print(json.dumps({
  "STATION_NAME": st.get("name", "radiokit"),
  "STATION_DESC": st.get("description", ""),
  "GENRE": st.get("genre", ""),
  "MOUNT": st.get("mount", "/stream.mp3"),
  "BITRATE": str(st.get("bitrate", 192)),
  "DOMAIN": st.get("public_url", "").replace("https://", "").rstrip("/"),
  "HOME": home, "RUN_USER": user, "RUN_GROUP": group, "USER_HOME": uhome, "UV": uv,
  "ICECAST_PORT": str(po.get("icecast", 8000)),
  "HARBOR_PORT": str(po.get("harbor", 8005)),
  "TELNET_PORT": str(po.get("liquidsoap_telnet", 1235)),
  "BRIDGE_PORT": str(po.get("bridge", 8097)),
  "CTL_PORT": str(po.get("ctl", 8098)),
  "WEBROOT": pa.get("webroot", "/var/www/radio"),
  "LOCATION": st.get("location", ""),
  "ADMIN_EMAIL": st.get("admin_email", ""),
  "LIVE_TITLE": st.get("live_title", "Live from the studio"),
  "STUDIO_SSH": so.get("ssh", ""),
  "STUDIO_SSH_PORT": str(so.get("ssh_port", 22)),
  "STUDIO_SSH_KEY": so.get("ssh_key", ""),
}, ensure_ascii=False))
PY
)

python3 - "$HOME_DIR" "$VALUES" "$ROOT" "$CFG" <<'PY'
import json, os, pathlib, re, sys, tomllib
home, values, root, cfg_path = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3], sys.argv[4]
cfg = tomllib.loads(pathlib.Path(cfg_path).read_text())

def render(text):
    def sub(m):
        key = m.group(1)
        return str(values.get(key, ""))
    return re.sub(r"@([A-Z0-9_]+)@", sub, text)

def put(tmpl, dest, mode=0o644):
    p = pathlib.Path(dest)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render(pathlib.Path(root, tmpl).read_text()))
    os.chmod(p, mode)
    print("   ->", dest)

env = {}
for line in pathlib.Path(home, "etc", "radio.env").read_text().splitlines():
    if "=" in line:
        k, v = line.split("=", 1); env[k] = v.strip()
env.update(values)

def render_env(text):
    def sub(m):
        return str(env.get(m.group(1), ""))
    return re.sub(r"@([A-Z0-9_]+)@", sub, text)

for tmpl, dest, mode in [
    ("templates/icecast.xml.tmpl", f"{home}/etc/icecast.xml", 0o600),
    ("templates/radio.liq.tmpl", f"{home}/etc/radio.liq", 0o600),
]:
    p = pathlib.Path(dest); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_env(pathlib.Path(root, tmpl).read_text())); os.chmod(p, mode)
    print("   ->", dest)

for tmpl, dest in [
    ("templates/systemd/icecast-radio.service.tmpl", f"{home}/systemd/icecast-radio.service"),
    ("templates/systemd/liquidsoap-radio.service.tmpl", f"{home}/systemd/liquidsoap-radio.service"),
    ("templates/systemd/ym-bridge.service.tmpl", f"{home}/systemd/ym-bridge.service"),
    ("templates/systemd/radio-ctl.service.tmpl", f"{home}/systemd/radio-ctl.service"),
]:
    put(tmpl, dest)

put("templates/Caddyfile.snippet", f"{home}/etc/Caddyfile.snippet")
put("templates/web/index.html.tmpl", f"{home}/web/index.html")
PY

# --- code + tools ----------------------------------------------------------
cp "$ROOT/server/radio_ctl.py" "$ROOT/server/ym_bridge.py" "$HOME_DIR/bin/"
cp "$ROOT/server/pyproject.toml" "$ROOT/server/uv.lock" "$HOME_DIR/server/"
mkdir -p "$HOME_DIR/scripts"
cp "$ROOT/scripts/relay.py" "$ROOT/scripts/build_catalog.py" "$HOME_DIR/scripts/"
if [[ -x "$UV_BIN" ]]; then
  "$UV_BIN" sync --project "$HOME_DIR/server" --quiet && echo "   synced server env (uv.lock)"
fi

# CLI config for the operator account
mkdir -p "$USER_HOME/.config/radiokit"
python3 - "$USER_HOME" "$CTL_TOKEN" "$CFG" <<'PY'
import json, pathlib, sys, tomllib
uhome, token, cfg_path = sys.argv[1], sys.argv[2], sys.argv[3]
st = tomllib.loads(pathlib.Path(cfg_path).read_text()).get("station", {})
url = st.get("public_url", "http://127.0.0.1").rstrip("/") + "/api"
p = pathlib.Path(uhome, ".config", "radiokit", "cli.json")
p.write_text(json.dumps({"url": url, "token": token}, indent=1))
p.chmod(0o600)
print("   ->", p)
PY

if [[ "${INSTALL_CLI:-0}" == "1" ]]; then
  install -m755 "$ROOT/bin/radio" "$USER_HOME/.local/bin/radio"
  echo "   -> $USER_HOME/.local/bin/radio"
fi

if [[ "$UNITS" == "1" ]]; then
  echo "== installing systemd units"
  sudo cp "$HOME_DIR"/systemd/*.service /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl enable --now icecast-radio ym-bridge radio-ctl
  sudo systemctl restart ym-bridge radio-ctl 2>/dev/null || true
  sudo cp "$ROOT/templates/systemd/liquidsoap-radio.service.tmpl" /dev/null 2>/dev/null || true
  sudo systemctl enable liquidsoap-radio
  echo "   start the engine with: sudo systemctl start liquidsoap-radio"
fi

echo
echo "Done. Next steps:"
echo "  1. Caddy snippet: $HOME_DIR/etc/Caddyfile.snippet  (paste into your Caddyfile, reload caddy)"
echo "  2. Build the catalogue: uv run --project $HOME_DIR/server python $ROOT/scripts/build_catalog.py --config $CFG"
echo "  3. Studio machine: run scripts/studio-install.sh (see docs/STUDIO.md)"
echo "  4. Console: radio status"
