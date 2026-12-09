#!/usr/bin/env python3
"""relay — render a MediaMTX config that forwards one ingest to several platforms.

    relay.py --config config.toml            # render + (optionally) restart mediamtx
    relay.py --config config.toml --on       # enable all destinations
    relay.py --config config.toml --off      # disable all destinations
    relay.py --config config.toml --status

Destinations live in config.toml:

    [relay]
    enabled = true
    rtmp_port = 1935
    srt_port = 8890
    hls_port = 8181

    [[relay.destination]]
    name = "telegram"
    url  = "rtmps://dc4-1.rtmp.t.me/s/"
    key  = ""            # never commit; read from relay.env when empty
    enabled = true

Keys can also come from $RADIOKIT_HOME/etc/relay.env as
RELAY_<NAME>_KEY=... and RELAY_<NAME>_URL=...
"""
import argparse, json, os, pathlib, re, subprocess, sys, tomllib

HOME_DEFAULT = pathlib.Path.home() / "radio"


def load_env(path):
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--on", action="store_true")
    ap.add_argument("--off", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--no-restart", action="store_true")
    a = ap.parse_args()

    cfg = tomllib.loads(pathlib.Path(a.config).read_text())
    home = pathlib.Path(cfg.get("paths", {}).get("home", HOME_DEFAULT))
    relay = cfg.get("relay", {})
    env = load_env(home / "etc" / "relay.env")
    radio_env = load_env(home / "etc" / "radio.env")
    ports = cfg.get("ports", {})

    dests = relay.get("destination", []) or []
    lines = []
    active = []
    for d in dests:
        name = d.get("name", "dest")
        if a.on:
            d["enabled"] = True
        if a.off:
            d["enabled"] = False
        if not d.get("enabled", True):
            continue
        url = d.get("url") or env.get(f"RELAY_{name.upper()}_URL", "")
        key = d.get("key") or env.get(f"RELAY_{name.upper()}_KEY", "")
        if not url:
            print(f"skip {name}: no url", file=sys.stderr)
            continue
        target = url if not key else url.rstrip("/") + "/#" + key
        lines.append(f"      - dest: {target}")
        active.append({"name": name, "target": target.split("#")[0]})

    if a.status:
        print(json.dumps({"destinations": active, "count": len(active)}, ensure_ascii=False))
        return

    forward = "\n".join(lines) if lines else "    []"

    values = {
        "RTSP_PORT": str(relay.get("rtsp_port", 8554)),
        "RTMP_PORT": str(relay.get("rtmp_port", 1935)),
        "HLS_PORT": str(relay.get("hls_port", 8181)),
        "SRT_PORT": str(relay.get("srt_port", 8890)),
        "PUBLISH_USER": relay.get("publish_user", "source"),
        "PUBLISH_PASSWORD": env.get("RELAY_PUBLISH_PASSWORD", ""),
        "SRT_PASSPHRASE": env.get("RELAY_SRT_PASSPHRASE", ""),
        "HARBOR_URL": f"icecast://source:{radio_env.get('HARBOR_PASSWORD', '')}@127.0.0.1:{ports.get('harbor', 8005)}",
        "FORWARD": forward,
    }
    tmpl = pathlib.Path(__file__).resolve().parent.parent / "templates" / "mediamtx.yml.tmpl"
    text = tmpl.read_text()
    for k, v in values.items():
        text = text.replace(f"@{k}@", str(v))
    out = home / "etc" / "mediamtx.yml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    print(f"rendered {out} with {len(active)} destination(s)")
    for x in active:
        print("  ->", x["name"], x["target"])

    if not a.no_restart:
        subprocess.run(["systemctl", "restart", "mediamtx-relay"], check=False)


if __name__ == "__main__":
    main()
