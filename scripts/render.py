#!/usr/bin/env python3
"""Render a radiokit template: @KEY@ placeholders -> values from config + extras."""
import pathlib, re, sys, tomllib


def load(config_path):
    cfg = tomllib.loads(pathlib.Path(config_path).read_text())
    station = cfg.get("station", {})
    ports = cfg.get("ports", {})
    paths = cfg.get("paths", {})
    values = {
        "STATION_NAME": station.get("name", "radiokit"),
        "STATION_DESC": station.get("description", ""),
        "GENRE": station.get("genre", ""),
        "MOUNT": station.get("mount", "/stream.mp3"),
        "BITRATE": str(station.get("bitrate", 192)),
        "DOMAIN": station.get("public_url", "").replace("https://", "").replace("http://", "").rstrip("/"),
        "HOME": paths.get("home", str(pathlib.Path.home() / "radio")),
        "ICECAST_PORT": str(ports.get("icecast", 8000)),
        "HARBOR_PORT": str(ports.get("harbor", 8005)),
        "TELNET_PORT": str(ports.get("liquidsoap_telnet", 1235)),
        "BRIDGE_PORT": str(ports.get("bridge", 8097)),
        "CTL_PORT": str(ports.get("ctl", 8098)),
        "WEBROOT": paths.get("webroot", "/var/www/radio"),
    }
    return values


def render(text, values):
    def sub(m):
        key = m.group(1)
        if key not in values:
            raise KeyError(f"unknown template placeholder @{key}@")
        return str(values[key])
    return re.sub(r"@([A-Z0-9_]+)@", sub, text)


if __name__ == "__main__":
    cfg_path, template, out = sys.argv[1], sys.argv[2], sys.argv[3]
    values = load(cfg_path)
    pathlib.Path(out).write_text(render(pathlib.Path(template).read_text(), values))
    print(out)
