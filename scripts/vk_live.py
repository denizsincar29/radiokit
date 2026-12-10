#!/usr/bin/env python3
"""Create a VK Video Live broadcast and store its RTMP endpoint for the relay.

    vk_live.py --token-file ~/vk_token --config config.toml --write-env
    vk_live.py --token-file ~/vk_token --group-id 123456 --title "DenizJazz live"

Uses video.startStreaming (VK API 5.199), which creates the broadcast when
video_id is omitted and returns video_stream_input_params {url, key}.
"""
import argparse, json, os, pathlib, sys, tomllib, urllib.parse, urllib.request

API = "https://api.vk.com/method/video.startStreaming"
V = "5.199"


def call(token, params):
    q = {"access_token": token, "v": V, **params}
    url = API + "?" + urllib.parse.urlencode(q)
    req = urllib.request.Request(url, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read())
    if "error" in data:
        err = data["error"]
        raise SystemExit(f"VK error {err.get('error_code')}: {err.get('error_msg')}")
    return data["response"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--token-file", default=os.path.expanduser("~/vk_token"))
    ap.add_argument("--token-env", default="VK_TOKEN")
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--home", default="")
    ap.add_argument("--group-id", type=int)
    ap.add_argument("--title", default="")
    ap.add_argument("--description", default="")
    ap.add_argument("--write-env", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    token = os.environ.get(a.token_env)
    if not token and os.path.exists(a.token_file):
        token = pathlib.Path(a.token_file).read_text().strip()
    if not token:
        raise SystemExit(f"no VK token (env {a.token_env} or {a.token_file})")

    cfg_path = pathlib.Path(a.config)
    cfg = tomllib.loads(cfg_path.read_text()) if cfg_path.exists() else {}
    st = cfg.get("station", {})
    title = a.title or f"{st.get('name', 'radiokit')} — live"
    params = {"name": title, "publish": 1}
    if a.description:
        params["description"] = a.description
    if a.group_id:
        params["group_id"] = a.group_id

    resp = call(token, params)
    p = resp.get("video_stream_input_params") or {}
    url, key = p.get("url", ""), p.get("key", "")
    if not url:
        raise SystemExit(f"no stream url in response: {json.dumps(resp)[:400]}")

    if a.json:
        print(json.dumps({"url": url, "key": key, "video": resp.get("video", {})},
                         ensure_ascii=False))
    else:
        print(f"broadcast: {title}")
        print(f"rtmp url : {url}")
        print(f"stream key: {key[:6]}… ({len(key)} chars)")

    if a.write_env:
        home = pathlib.Path(a.home or cfg.get("paths", {}).get("home", pathlib.Path.home() / "radio"))
        env_path = home / "etc" / "relay.env"
        env_path.parent.mkdir(parents=True, exist_ok=True)
        lines = {}
        if env_path.exists():
            for line in env_path.read_text().splitlines():
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    lines[k.strip()] = v.strip()
        lines["RELAY_VK_URL"] = url
        lines["RELAY_VK_KEY"] = key
        env_path.write_text("\n".join(f"{k}={v}" for k, v in lines.items()) + "\n")
        os.chmod(env_path, 0o600)
        print(f"wrote {env_path} (RELAY_VK_URL / RELAY_VK_KEY)")


if __name__ == "__main__":
    main()
