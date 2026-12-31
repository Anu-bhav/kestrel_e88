# ADR 0007 — Indoor detune of absolute-stick profile gains

- Status: Accepted (2027-01-01)

## Context

After the Phase 11 stick shaping landed (ADR 0006), the pilot still found the
gamepad cyclic/yaw response too sensitive for indoor flying, even in the
default **Precise** profile. The Phase 11 presets were Precise
`stick_expo=0.70, stick_scale=0.65`, Normal `0.45/0.85`, Aggressive
`0.15/1.00`.

## Decision

Reduce absolute-stick authority in **all three** profile presets (keyboard
`expo_factor`, keyboard ramps, plugins and throttle's full idle→max range are
unchanged):

| Profile | `stick_expo` (old → new) | `stick_scale` (old → new) |
|---------|:------------------------:|:-------------------------:|
| Precise (default) | 0.70 → **0.90** | 0.65 → **0.45** |
| Normal | 0.45 → **0.65** | 0.85 → **0.65** |
| Aggressive | 0.15 → **0.35** | 1.00 → **0.85** |

Resulting cyclic/yaw authority (`|v|^(1 + stick_expo) · stick_scale`):

| Profile | Quarter stick | Half stick | Full stick |
|---------|:-------------:|:----------:|:----------:|
| Precise | 3.2 % | 12.1 % | 45 % |
| Normal | 6.6 % | 20.7 % | 65 % |
| Aggressive | 13.1 % | 33.3 % | 85 % |

- Throttle still uses the profile `stick_expo` curve around hover, so the
  stronger expo also softens small throttle inputs near hover (half stick in
  Precise: raw 173.65 / wire byte 162, was 175.08 / 167).
- The persisted **Stick sensitivity** slider (`0.30–1.00`, default `1.00`)
  still multiplies cyclic/yaw gain on top, and the profile ordering
  Precise < Normal < Aggressive is preserved.
- Autopilot plugins remain on `DirectStrategy(shaped=False)` and are
  unaffected.

## Consequences

- Full gamepad yaw in Precise now maps to wire byte ~185 (was ~210); Normal
  to ~211; Aggressive to ~236.
- Any existing `data/input.json` with `stick_sensitivity: 1.0` immediately
  gets the gentler presets without migration.
- Tests, README tables and wire goldens updated; this ADR supersedes the
  preset numbers in ADR 0006.
