#!/usr/bin/env python3
"""radio-ctl — JSON control API for a radiokit station.

Environment:
    RADIOKIT_HOME   station root (default: ~/radio)
    RADIO_CTL_TOKEN   bearer token (or read from $RADIOKIT_HOME/etc/ctl.env)

Endpoints (all require `Authorization: Bearer <token>`):
    GET  /status
    POST /play    {"kind": "album|artist|genre|track", "query": "..."}
    POST /queue   {"query": "..."}
    POST /label   {"text": "..."}          empty text clears the label
    POST /stream  {"action": "start|stop"}
    POST /volume  {"value": 0..100} or {"delta": -5}
    POST /skip
"""
import base64, json, os, pathlib, socket, subprocess, sys, threading, time, tomllib
import urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from yandex_music import Client

HOME = pathlib.Path(os.environ.get("RADIOKIT_HOME", pathlib.Path.home() / "radio"))
CONFIG = HOME / "config.toml"
CFG = tomllib.loads(CONFIG.read_text()) if CONFIG.exists() else {}
STATION = CFG.get("station", {})
PORTS = CFG.get("ports", {})
STUDIO = CFG.get("studio", {})

STATE = HOME / "etc" / "control.json"
RADIO_ENV = HOME / "etc" / "radio.env"
CTL_ENV = HOME / "etc" / "ctl.env"
MOUNT = STATION.get("mount", "/stream.mp3")
NAME = STATION.get("name", "radiokit")
PORT = int(PORTS.get("ctl", 8098))

if not os.environ.get("RADIO_CTL_TOKEN") and CTL_ENV.exists():
    for line in CTL_ENV.read_text().split():
        if line.startswith("RADIO_CTL_TOKEN="):
            os.environ["RADIO_CTL_TOKEN"] = line.split("=", 1)[1]
TOKEN = os.environ.get("RADIO_CTL_TOKEN", "")

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
       "-p", str(STUDIO.get("ssh_port", 22))]
if STUDIO.get("ssh_key"):
    SSH += ["-i", os.path.expanduser(STUDIO["ssh_key"])]
SSH += [STUDIO.get("ssh", "localhost")]
SERVICE = STUDIO.get("service", "radio-live.service")
NODES = STUDIO.get("input_nodes", [])

lock = threading.Lock()


def radio_env():
    out = {}
    if RADIO_ENV.exists():
        for line in RADIO_ENV.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                out[k] = v.strip()
    return out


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


def load_state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {"mode": "catalog", "station": None, "now": [], "label": "", "volume": 100}


def save_state(st):
    with lock:
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False))
        tmp.replace(STATE)


client = Client(ym_token()).init()


def _norm(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return " ".join(ch for ch in s if ch.isalnum() or ch == " ").strip()


def _score(query, title, artists):
    import difflib
    return difflib.SequenceMatcher(None, _norm(query), _norm(title) + " " + _norm(artists)).ratio()


def _best(items, query, title_of, artists_of):
    scored = [(_score(query, title_of(i), artists_of(i)), i) for i in items]
    scored.sort(key=lambda x: -x[0])
    return scored[0][1] if scored else None


def find_album(query):
    items = (client.search(query, type_="album").albums or None)
    items = items.results if items else []
    if items:
        return _best(items, query, lambda a: a.title,
                     lambda a: ", ".join(x.name for x in (a.artists or [])))
    words = query.split()
    for q in (words[-1], " ".join(words[-3:])):
        if not q:
            continue
        r = client.search(q, type_="album")
        items = (r.albums.results if r.albums else []) or []
        if items:
            return _best(items, query, lambda a: a.title,
                         lambda a: ", ".join(x.name for x in (a.artists or [])))
    return None


def find_artist(query):
    r = client.search(query, type_="artist")
    items = (r.artists.results if r.artists else []) or []
    return _best(items, query, lambda a: a.name, lambda a: "") if items else None


def find_track(query):
    r = client.search(query, type_="track")
    items = (r.tracks.results if r.tracks else []) or []
    return _best(items, query, lambda t: t.title,
                 lambda t: ", ".join(x.name for x in (t.artists or []))) if items else None


def album_with_tracks(album_id):
    full = client.albums_with_tracks(album_id)
    tracks = []
    for v in full.volumes or []:
        tracks += v
    return full, tracks


def icecast_meta(song):
    e = radio_env()
    q = urllib.parse.urlencode({"mount": MOUNT, "mode": "updinfo",
                                "charset": "UTF-8", "song": song})
    url = f"http://127.0.0.1:{PORTS.get('icecast', 8000)}/admin/metadata?{q}"
    cred = base64.b64encode(f"admin:{e.get('ICECAST_ADMIN_PASSWORD', '')}".encode()).decode()
    req = urllib.request.Request(url, headers={"Authorization": "Basic " + cred})
    try:
        urllib.request.urlopen(req, timeout=5).read()
        return True
    except Exception as ex:
        print("icecast metadata failed:", ex, flush=True)
        return False


def status():
    now = {}
    try:
        url = f"http://127.0.0.1:{PORTS.get('icecast', 8000)}/status-json.xsl"
        d = json.loads(urllib.request.urlopen(url, timeout=5).read())
        s = d["icestats"].get("source")
        s = (s[0] if isinstance(s, list) else s) or {}
        now = {"title": s.get("title"), "listeners": s.get("listeners", 0)}
    except Exception:
        pass
    try:
        live = subprocess.run(SSH + [f"systemctl --user is-active {SERVICE}"],
                              capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        live = "unknown"
    st = load_state()
    return {"now": now, "mode": st.get("mode"), "station": st.get("station"),
            "label": st.get("label"), "volume": st.get("volume"),
            "queue": len(st.get("now") or []), "live_service": live}


def do_play(kind, query):
    st = load_state()
    kind = (kind or "").lower()
    if kind == "album":
        al = find_album(query)
        if not al:
            return {"ok": False, "error": "album not found"}
        full, trs = album_with_tracks(al.id)
        ids = [t.id for t in trs]
        if not ids:
            return {"ok": False, "error": "album has no tracks"}
        st.update(mode="catalog", station=None, now=ids)
        save_state(st)
        return {"ok": True, "what": f"album '{full.title}' — {len(ids)} tracks queued",
                "album": full.title}
    if kind == "artist":
        a = find_artist(query)
        if not a:
            return {"ok": False, "error": "artist not found"}
        st.update(mode="station", station=f"artist:{a.id}", now=[])
        save_state(st)
        return {"ok": True, "what": f"artist station '{a.name}'"}
    if kind == "genre":
        st.update(mode="station", station=f"genre:{query.strip()}", now=[])
        save_state(st)
        return {"ok": True, "what": f"genre station '{query.strip()}'"}
    if kind == "track":
        tr = find_track(query)
        if not tr:
            return {"ok": False, "error": "track not found"}
        st.update(mode=st.get("mode") or "catalog",
                  now=[tr.id] + (st.get("now") or []))
        save_state(st)
        return {"ok": True, "what": f"track {tr.title}"}
    return {"ok": False, "error": "kind must be album|artist|genre|track"}


def do_queue(query):
    st = load_state()
    tr = find_track(query)
    if not tr:
        return {"ok": False, "error": "track not found"}
    st["now"] = (st.get("now") or []) + [tr.id]
    save_state(st)
    return {"ok": True, "what": f"queued {tr.title}"}


def do_label(text):
    st = load_state()
    text = (text or "").strip()
    st["label"] = text
    save_state(st)
    if text:
        icecast_meta(text)
        return {"ok": True, "what": f"label set: {text}"}
    return {"ok": True, "what": "label cleared"}


def do_stream(action):
    if action not in ("start", "stop"):
        return {"ok": False, "error": "start|stop"}
    r = subprocess.run(SSH + [f"systemctl --user {action} {SERVICE}"],
                       capture_output=True, text=True, timeout=30)
    ok_ = r.returncode == 0
    if action == "stop":
        st = load_state(); st["label"] = ""; save_state(st)
    return {"ok": ok_, "what": f"studio {action}ed",
            "error": r.stderr.strip()[:200] if not ok_ else None}


def do_volume(value=None, delta=None):
    st = load_state()
    vol = int(st.get("volume") or 100)
    if value is not None:
        vol = int(value)
    if delta is not None:
        vol += int(delta)
    vol = max(0, min(100, vol))
    st["volume"] = vol
    save_state(st)
    if not NODES:
        return {"ok": True, "what": f"gain {vol}% (no studio nodes configured)"}
    sets = "; ".join(f"wpctl set-volume {n} {vol/100:.2f} 2>/dev/null" for n in NODES)
    r = subprocess.run(SSH + [sets], capture_output=True, text=True, timeout=20)
    return {"ok": r.returncode == 0, "what": f"input gain {vol}%"}


def do_relay(action):
    script = str(HOME / "scripts" / "relay.py")
    cfg = str(HOME / "config.toml")
    if action not in ("on", "off", "status"):
        return {"ok": False, "error": "on|off|status"}
    cmd = [sys.executable, script, "--config", cfg]
    if action == "on":
        cmd.append("--on")
    elif action == "off":
        cmd.append("--off")
    else:
        cmd.append("--status")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if action == "status":
        return {"ok": r.returncode == 0, "what": r.stdout.strip() or r.stderr.strip()}
    if r.returncode == 0:
        subprocess.run(["systemctl", "restart", "mediamtx-relay"], check=False)
    return {"ok": r.returncode == 0, "what": f"relay {action}", "error": r.stderr[:200] or None}


def do_skip():
    try:
        sk = socket.create_connection(("127.0.0.1", int(PORTS.get("liquidsoap_telnet", 1235))), 3)
        sk.sendall(b"ym_dj.flush_and_skip\n")
        time.sleep(0.3)
        sk.close()
        return {"ok": True, "what": "skipped"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


class H(BaseHTTPRequestHandler):
    def _auth(self):
        return not TOKEN or self.headers.get("Authorization") == "Bearer " + TOKEN

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._auth():
            return self._json({"ok": False, "error": "unauthorized"}, 401)
        p = urllib.parse.urlparse(self.path).path
        if p == "/status":
            return self._json(status())
        if p == "/health":
            return self._json({"ok": True, "station": NAME})
        return self._json({"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        if not self._auth():
            return self._json({"ok": False, "error": "unauthorized"}, 401)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            data = {}
        p = urllib.parse.urlparse(self.path).path
        try:
            if p == "/play":
                res = do_play(data.get("kind"), data.get("query", ""))
            elif p == "/queue":
                res = do_queue(data.get("query", ""))
            elif p == "/label":
                res = do_label(data.get("text", ""))
            elif p == "/stream":
                res = do_stream(data.get("action"))
            elif p == "/volume":
                res = do_volume(data.get("value"), data.get("delta"))
            elif p == "/relay":
                res = do_relay(data.get("action"))
            elif p == "/skip":
                res = do_skip()
            else:
                res = {"ok": False, "error": "not found"}
        except Exception as e:
            res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        self._json(res)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print(f"{NAME} control on :{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
