# Pitfalls

Lessons from building DenizJazz Radio; each one cost real debugging time.

## Liquidsoap

- **`input.harbor` has a 12 s default buffer.** Until it fills, the source is not
  "ready", so `fallback` never switches to it. Always pass `buffer=1.` / `buffer=2.`
- **Live sources carry no metadata.** Icecast keeps showing the last auto-DJ
  track. Wrap the harbor source in
  `metadata.map(insert_missing=true, fun (_m) -> [("title", "...")], live)`.
- **Cutting a playing request** is only possible with the telnet command
  `ym_dj.flush_and_skip` (every `request.dynamic` exposes `.flush_and_skip`).
- **`request.dynamic` on HTTP without `native=true`** downloads each track to
  `/tmp` (which is often tmpfs = RAM) before playing, and adds a gap. Use
  `native=true`.
- **`mksafe` is mandatory** around `request.dynamic` and around any fallback of
  fallible sources before `output.icecast`, otherwise: "That source is fallible".
- Transitions on `fallback` are `fun (old, new) -> ...` pairs; `fade.in` takes
  only one source. Long fades (3 s) smear the previous feed over the new one
  while reconnecting — keep live fades short (0.5 s in, 1 s out).

## Studio capture

- **Never `amerge` two separate PipeWire capture nodes.** Each stream has its own
  latency, which shows up as a phantom ~200 ms echo and a stereo image that
  drifts. Merge inside the graph instead: a null sink plus `pw-link`, then
  capture the sink's monitor.
- MOTU-class interfaces expose every input as a **mono node**
  (`...HiFi__Line3__source`); analog inputs 3/4 are `Line In L/R`.
- Opening the ALSA device directly (`hw:3,0`) fights with PipeWire; stay in
  PipeWire.
- systemd does not expand `$VARS` inside `ExecStart`; wrap ffmpeg in a script
  that sources the env file, or use `EnvironmentFile` + a wrapper.
- `ExecStop=kill -INT` makes the unit end in `failed`. Prefer `KillSignal=SIGINT`
  plus `SuccessExitStatus=255`.

## Stream delivery

- **MP3/ICY has no "drop stale buffer" message.** Lower Icecast `burst-size`
  (16 KB starts in <1 s) and give the page a "jump to live" button that reloads
  the source with a cache-busting query.
- MediaMTX v1.22: quote `rtmpEncryption: "no"` (bare `no` is YAML `false`), use
  `authMethod: internal` + `authInternalUsers` (per-path `publishUser` was
  removed), `runOnReady` is now `runOnAvailable`, and HLS answers with a
  `?cookieCheck=1` redirect that breaks behind a path prefix unless you rewrite
  the `Location` header.
- `aria-live` blocks re-announce on **every** DOM mutation. Update the text only
  when the track actually changes; keep counters out of the live region.

## Yandex Music

- `artist.get_albums()` returns albums **without volumes**; use
  `client.albums_with_tracks(id)`.
- Signed CDN links expire in hours — resolve per track, never store them.
- Without a Plus subscription the API silently serves `smart_preview` clips
  (30–70 s). Compare against `duration_ms` when in doubt.
- `annotate:` URIs break on quotes, colons and newlines in tags; sanitize before
  building them.
