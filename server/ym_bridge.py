#!/usr/bin/env python3
"""ym-bridge — turns a Yandex Music catalogue into Liquidsoap request URIs.

Serves `GET /next` returning one line:

    annotate:title="..",artist="..",album="..":https://api.music.yandex.net/...

Liquidsoap's `request.dynamic(native=true, ...)` calls it once per finished
track. Sources, in priority order:

1. `now[]` in control.json (tracks queued by radio-ctl),
2. a Yandex Rotor station (`artist:<id>` / `genre:<name>`) when mode == "station",
3. a random pick from catalog.json.

Environment:
    RADIOKIT_HOME   station root (default: ~/radio)
    YA_MUSIC_TOKEN  Yandex Music token (or $RADIOKIT_HOME/etc/ym.env)
"""
import json, os, pathlib, random, shutil, threading, time, tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from yandex_music import Client

HOME = pathlib.Path(os.environ.get("RADIOKIT_HOME", pathlib.Path.home() / "radio"))
CONFIG = HOME / "config.toml"
CFG = tomllib.loads(CONFIG.read_text()) if CONFIG.exists() else {}
PORTS = CFG.get("ports", {})
PORT = int(PORTS.get("bridge", 8097))
AHEAD = int(os.environ.get("YM_PREFETCH", "4"))

CATALOG = HOME / "etc" / "catalog.json"
STATE = HOME / "etc" / "control.json"


def ym_token():
    t = os.environ.get("YA_MUSIC_TOKEN")
    if t:
        return t
    local = HOME / "etc" / "ym.env"
    if local.exists():
        for line in local.read_text().splitlines():
            if line.startswith("YA_MUSIC_TOKEN="):
                return line.split("=", 1)[1].strip()
    raise SystemExit("YA_MUSIC_TOKEN is not set")


catalog = json.loads(CATALOG.read_text()) if CATALOG.exists() else []
by_id = {t["id"]: t for t in catalog}
queue = []
lock = threading.Lock()


def state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def stash(st):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False))
    shutil.move(str(tmp), str(STATE))


def clean(s):
    return (s or "").replace('"', "").replace("\n", " ").replace(":", " ").strip()


class Resolver:
    def __init__(self):
        self.client = Client(ym_token()).init()

    def uri(self, track_id):
        tr = self.client.tracks([track_id])[0]
        infos = [i for i in tr.get_download_info(get_direct_links=True)
                 if i.direct_link and i.codec == "mp3"]
        if not infos:
            raise RuntimeError("no direct link")
        best = sorted(infos, key=lambda i: i.bitrate_in_kbps)[-1]
        meta = by_id.get(track_id, {})
        title = clean(tr.title or meta.get("title"))
        artist = clean(", ".join(a.name for a in (tr.artists or []) if a.name)
                       or meta.get("artist"))
        album = clean(meta.get("album"))
        return f'annotate:title="{title}",artist="{artist}",album="{album}":{best.direct_link}'

    def station_ids(self, station, count):
        r = self.client.rotor_station_tracks(station, queue=count)
        seq = getattr(r, "sequence", r) or []
        return [x.track.id for x in seq
                if getattr(x, "track", None) is not None and getattr(x.track, "id", None)]


resolver = Resolver()


def refill():
    while True:
        with lock:
            need = AHEAD - len(queue)
        picks = []
        st = state()
        pending = list(st.get("now") or [])
        while need > 0 and pending:
            picks.append(pending.pop(0))
            need -= 1
        if picks:
            st["now"] = pending
            stash(st)
        if need > 0 and st.get("mode") == "station" and st.get("station"):
            try:
                picks += resolver.station_ids(st["station"], need)[:need]
            except Exception as e:
                print("station failed:", e, flush=True)
        while need > 0 and catalog:
            picks.append(random.choice(catalog)["id"])
            need -= 1
        for tid in picks:
            try:
                uri = resolver.uri(tid)
                with lock:
                    queue.append({"uri": uri})
            except Exception as e:
                print("resolve failed:", tid, e, flush=True)
                time.sleep(0.4)
        if not picks:
            time.sleep(2)


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/next"):
            with lock:
                item = queue.pop(0) if queue else None
            if item is None:
                self.send_response(503); self.end_headers(); return
            body = (item["uri"] + "\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/health"):
            with lock:
                n = len(queue)
            body = json.dumps({"queued": n, "catalog": len(catalog)}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404); self.end_headers()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print(f"ym-bridge on :{PORT}, catalogue {len(catalog)} tracks", flush=True)
    threading.Thread(target=refill, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
