# Studio machine

The studio is any Linux box with the audio interface. It only needs to:

1. expose the interface's inputs as a **single stereo PipeWire source**,
2. publish that source to the station's harbor **while there is signal**,
3. be reachable over SSH (the control API toggles a user unit).

## 1. Find the capture ports

```sh
pw-link -o | grep -i line
# alsa_input.usb-MOTU_M4_...HiFi__Line3__source:capture_MONO
# alsa_input.usb-MOTU_M4_...HiFi__Line4__source:capture_MONO
```

## 2. Install

```sh
./scripts/studio-install.sh \
  --left  alsa_input.usb-MOTU_M4_...HiFi__Line3__source:capture_MONO \
  --right alsa_input.usb-MOTU_M4_...HiFi__Line4__source:capture_MONO \
  --harbor "icecast://source:$HARBOR_PASSWORD@<station>:18005/live"
```

This writes `~/.config/radiokit/studio.json`, installs `radiokit-gate`,
`radiokit-mix-setup`, `radiokit-level` and the `radio-live.service` user unit.

If the station lives on another host, keep the harbor private and forward it:

```sh
ssh -N -L 18005:127.0.0.1:8005 tunnel@station.example.org -i ~/.ssh/studio_key
```

## 3. Check the input

```sh
radiokit-level     # plays nothing, just measures the two inputs for 4 s
```

## 4. Use it

```sh
systemctl --user start radio-live.service    # begin listening for signal
systemctl --user status radio-live.service
journalctl --user -u radio-live -f           # "signal -22.4 dB -> ON AIR"
```

The gate publishes only while RMS stays above `on_db` (-50 dBFS by default) and
stops after `release` seconds of silence (30 s), so between pieces the auto-DJ
returns on its own.

## Volume

`radio vol 70` sets the PipeWire capture-node volume (`wpctl set-volume`), which
is applied before the gate and therefore before the encoder. The interface's
physical gain knob still matters: set it so a fortissimo chord peaks around
-6 dBFS.
