# Running Kestrel E88 on Android (Termux + proot Ubuntu)

The console can run entirely on one Android phone: the phone joins the E88's
Wi-Fi access point, the Python backend runs inside Termux, and Chrome on the
same phone opens `http://127.0.0.1:8000` with a Bluetooth PS4 controller driving
the Gamepad API.

Use **Termux + proot-distro Ubuntu**, not native Termux: PyPI ships glibc
(`manylinux`) aarch64 wheels for every compiled dependency (`numpy`,
`opencv-python-headless`, `simplejpeg`, `pydantic-core`, `uvloop`,
`httptools`, `watchfiles`), while native Termux uses Android's bionic libc and
would have to compile them from source. Inside `proot-distro` Ubuntu those
wheels install directly.

Tested dependency availability on PyPI (aarch64 manylinux wheels for Python
3.12–3.14), not on a specific phone model.

## 1. Install proot-distro Ubuntu (on normal Wi-Fi / mobile data)

The drone AP has no internet, so do all installation first while the phone has
a normal connection. Install Termux (F-Droid or GitHub build), then:

```bash
pkg update && pkg upgrade
pkg install proot-distro git
proot-distro install ubuntu
proot-distro login ubuntu
```

Inside the Ubuntu shell:

```bash
apt update && apt install -y curl git python3 python3-venv
curl -LsSf https://astral.sh/uv/install.sh | sh
source "$HOME/.local/bin/env"
git clone https://github.com/Anu-bhav/kestrel_e88.git
cd kestrel_e88

# Runtime only (skips pytest/ruff/ty) — drop --no-dev for the full dev setup.
uv sync --no-dev
```

`uv` installs to `~/.local/bin`; if a new shell cannot find it, run
`source "$HOME/.local/bin/env"` (or open a fresh `proot-distro login ubuntu`).
Ubuntu's Python 3.12 already satisfies `requires-python >=3.11`. If `uv sync`
cannot find a suitable interpreter, run `uv python install 3.12` first and
then `uv sync --no-dev --python 3.12`.

## 2. Run it on the drone's hotspot

1. In **Termux** (outside proot), hold a wake lock so Android does not freeze
   the server when the screen dims:

   ```bash
   termux-wake-lock
   ```

   Also set Android battery optimization for Termux to **Unrestricted**.

2. Connect the phone to the E88 access point. Accept the "no internet — stay
   connected" prompt, and turn off mobile-data auto-switch / "smart network
   switch" so Android does not silently drop the AP.

3. From Termux, enter Ubuntu and start the app:

   ```bash
   proot-distro login ubuntu
   cd kestrel_e88
   uv run --no-dev kestrel-e88
   ```

   (Omit `--no-dev` if you installed the dev group; `uv run kestrel-e88`
   works either way.)

4. The defaults already match the E88 WiFi_CAM variant:

   | Setting | Default |
   |---------|---------|
   | `DRONE_IP` | `192.168.4.153` |
   | `CONTROL_PORT` (UDP) | `8090` |
   | `VIDEO_PORT` (UDP) | `8080` |
   | `WEB_HOST` / `WEB_PORT` | `127.0.0.1` / `8000` |

   If your drone's IP differs, `cp .env.example .env` and edit `DRONE_IP`.
   Keep `WEB_HOST=127.0.0.1`: the app has no authentication, and loopback means
   no other device on the drone AP can reach the console. Check connectivity
   with `ping -c 1 192.168.4.153`.

## 3. PS4 controller + browser

1. Pair the DualShock 4 in Android **Settings → Bluetooth** (hold **PS +
   Share** until the light bar double-flashes; it appears as *Wireless
   Controller*). PS4 over Bluetooth and Wi-Fi work at the same time on Android.
2. Open **Chrome** on the phone (a real browser tab, not an in-app WebView) at
   `http://127.0.0.1:8000`. `localhost` counts as a secure context, which the
   Gamepad API requires.
3. Press a button on the controller after the page loads so Chrome fires
   `gamepadconnected`. The status pill should show **Gamepad: PS4 connected**
   and input auto-switches to Gamepad mode.

Controls in the console: left stick yaw / throttle, right stick roll / pitch,
**Triangle** takeoff, **Square** land, **Circle** E-STOP, **L1** calibrate,
**R1** arm (preflight-gated, works while disarmed). Headless toggle is in the
controls drawer. If the sticks still feel too sensitive, lower **Stick
sensitivity** under *Input tuning* (Precise profile already curves and caps
cyclic/yaw).

Keep Chrome in the foreground and the screen on while flying. Hiding the tab,
switching apps or locking the screen makes the app drop inputs and the
controller failsafes all axes to neutral within ~0.5–1 s.

## 4. Performance and safety notes

- **Stay on Raw video.** Enhanced (OpenCV non-local-means denoise) is heavy on
  phone CPU, drains battery, and may exceed the 2 s frame timeout and fall
  back to raw. The default console view is Raw.
- Photo capture and recording work, but add CPU and storage load; test them on
  the ground first.
- No root or port forwarding is needed: control and video are outbound UDP to
  the drone, and the video socket binds an ephemeral port that the drone
  replies to after `Bv`.
- First run with the props off: confirm the live feed, verify the axis
  readout/quadrants respond to sticks, arm and disarm, then fly line of sight.
- The console has no external fonts or CDN assets, so it works fully offline
  on the drone AP.

## 5. Updating

Inside Ubuntu:

```bash
cd kestrel_e88
git pull
uv sync --no-dev
```

Then restart `uv run --no-dev kestrel-e88`.

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `uv: command not found` | `source "$HOME/.local/bin/env"` (or log out/in of proot Ubuntu) |
| `uv sync` tries to compile packages | Make sure you are inside `proot-distro login ubuntu`, not the native Termux shell; check `uname -m` is `aarch64` |
| `Gamepad: not detected` | Focus Chrome, press a button on the pad, confirm it is paired in Android Bluetooth, use Chrome rather than an embedded browser |
| Standby "NO LIVE FEED" | Phone not on the E88 AP, `DRONE_IP` changed, or Android switched to mobile data; `ping 192.168.4.153` from Ubuntu |
| Server stops when screen turns off | `termux-wake-lock` in Termux, battery optimization **Unrestricted** for Termux, keep screen on / charging |
| Controls stop when switching apps | Expected failsafe; return to Chrome and re-arm as needed |
