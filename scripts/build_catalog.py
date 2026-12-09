#!/usr/bin/env python3
"""Build etc/catalog.json (track ids + metadata) from a list of albums/artists.

Usage:
    YA_MUSIC_TOKEN=... uv run --project server python scripts/build_catalog.py \
        --config config.toml --list examples/catalog.example.toml
"""
import argparse, json, pathlib, unicodedata

from yandex_music import Client


def norm(s):
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(ch for ch in s if ch.isalnum() or ch == " ")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--list", default="examples/catalog.example.toml")
    ap.add_argument("--out", default="")
    a = ap.parse_args()

    import tomllib
    cfg = tomllib.loads(pathlib.Path(a.config).read_text())
    home = pathlib.Path(cfg.get("paths", {}).get("home", str(pathlib.Path.home() / "radio")))
    out = pathlib.Path(a.out or home / "etc" / "catalog.json")
    want = tomllib.loads(pathlib.Path(a.list).read_text())

    c = Client().init()
    tracks, seen = [], set()

    for entry in want.get("album", []):
        artist_q, album_q = entry["artist"], entry["album"]
        try:
            r = c.search(artist_q, type_="artist")
            items = (r.artists.results if r.artists else []) or []
            if not items:
                print(f"artist not found: {artist_q}")
                continue
            artist = items[0]
            album = None
            for al in artist.get_albums():
                names = " ".join(norm(x.name) for x in (al.artists or []))
                if norm(album_q) in norm(al.title) and norm(artist.name) in names:
                    album = al
                    break
            if album is None:
                print(f"album not found: {artist_q} / {album_q}")
                continue
            full = c.albums_with_tracks(album.id)
            added = 0
            for vol in full.volumes or []:
                for tr in vol:
                    if tr.id in seen:
                        continue
                    seen.add(tr.id)
                    tracks.append({
                        "id": tr.id, "title": tr.title,
                        "artist": ", ".join(x.name for x in (tr.artists or []) if x.name),
                        "album": full.title, "year": full.year,
                        "duration_ms": tr.duration_ms,
                    })
                    added += 1
            print(f"album '{full.title}': {added} tracks")
        except Exception as e:
            print(f"error on {artist_q} / {album_q}: {e}")

    for entry in want.get("artist", []):
        name = entry["name"]
        try:
            r = c.search(name, type_="artist")
            items = (r.artists.results if r.artists else []) or []
            if not items:
                print(f"artist not found: {name}")
                continue
            artist = items[0]
            added = 0
            for al in artist.get_albums()[:5]:
                full = c.albums_with_tracks(al.id)
                for vol in full.volumes or []:
                    for tr in vol:
                        if tr.id in seen:
                            continue
                        seen.add(tr.id)
                        tracks.append({
                            "id": tr.id, "title": tr.title,
                            "artist": ", ".join(x.name for x in (tr.artists or []) if x.name),
                            "album": full.title, "year": full.year,
                            "duration_ms": tr.duration_ms,
                        })
                        added += 1
            print(f"artist '{artist.name}': {added} tracks")
        except Exception as e:
            print(f"error on artist {name}: {e}")

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(tracks, ensure_ascii=False, indent=0))
    print(f"catalogue: {len(tracks)} tracks -> {out} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
