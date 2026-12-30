# E88 WiFi_CAM protocol audit — original app vs. Kestrel E88

Research date: 2026-12-30. Sources of truth (paths under `APKDecompile/`,
`e88pilot/` and `e88-reverse-engineering/` live in the sibling
`/home/anon/E88_Wifi_cam_drone_control` workspace):

- **WiFi_CAM 6.2.2 APK** (`com.tzh.wifi.wificam`, APKPure) — decompiled with jadx 1.5.4
  (`APKDecompile/decompiled/wificam622/`), plus the earlier 6.1.8 decompile
  (`APKDecompile/BaseCmd.java`, `Camera.java`).
- **Native `lib/arm64-v8a/libCamera.so`** from 6.2.2 — decompiled with Ghidra 12.1.4
  via REA (`APKDecompile/apks/native/wificam_libCamera.so`; socket state machine,
  command globals, JNI bridge).
- **RC+FPV 1.9.3 XAPK** (`com.cooingdv.rcfpv`, APKPure) — decompiled; checked for
  E88 WiFi_CAM support.
- **TH+FPV 4.6.1 APK** (`com.tzh.wifi.thfpv.activity`, app label `TH FPV`,
  APKPure) — decompiled with jadx (`APKDecompile/decompiled/thfpv461/`), native
  copy `APKDecompile/apks/native/thfpv_libCamera.so`.
- **HK-8K_WiFi 4.5.3 APK** (`com.tzh.wifi.lidirc.activity`, app label
  `HQ-8K_WiFi`, APKPure) — decompiled with jadx
  (`APKDecompile/decompiled/hk8k453/`), native copy
  `APKDecompile/apks/native/hk8k_libCamera.so`.
- Prior live-capture artifacts in `e88pilot/packets/` and
  `e88-reverse-engineering/` (different drone variants; see §7).

Our implementation under audit: `kestrel_e88/protocol/e88_rc.py`,
`kestrel_e88/protocol/e88_video.py`, `kestrel_e88/models/e88_rc.py`,
`kestrel_e88/control/flight_controller.py`.

---

## 1. Verdict summary

| # | Protocol element | Original app (6.2.2 + libCamera.so) | Kestrel E88 | Verdict |
|---|------------------|--------------------------------------|-------------|---------|
| 1 | 8-byte control frame `66 R P T Y F CS 99` @ UDP 8090 | ✔ 25 Hz (40 ms) | ✔ 25 Hz deadline loop | ✅ match |
| 2 | Checksum = XOR(bytes 1–5), sanitised past `0x66`/`0x99` | ✔ | ✔ identical | ✅ match |
| 3 | Flag `0x01` takeoff | ✔ pulsed, cleared after >20 ticks | ✔ `ONE_SHOT_TICKS = 20` | ✅ match |
| 4 | Flag `0x02` land (One-Key Land) | ✔ pulsed >20 ticks | ✔ | ✅ match |
| 5 | Flag `0x04` emergency stop | ✔ pulsed >20 ticks | ✔ | ✅ match |
| 6 | Flag `0x10` headless (toggle) | ✔ held while mode on | ✔ | ✅ match |
| 7 | Flag `0x80` checkout/calibrate (trim-reset + gyro checkout) | ✔ pulsed >20 ticks | ✔ mapped to calibrate | ✅ match |
| 8 | Throttle byte range 0..255 (`MAX_POW_VALUE = 255`), centre `0x80` | ✔ | ✔ (byte-equivalent: model clamps 50..200 → byte 0..255) | ✅ match |
| 9 | Cyclic yaw ±128 / roll ±127 / pitch ±127 around `0x80` | ✔ | ✔ (byte-equivalent) | ✅ match |
| 10 | **Flag `0x08` rotate — flip/roll stunt** | ✔ set on full-stick deflection, held ~2 s, then cleared | ✔ `FLIP_ENABLED` gated (default off), 50-tick (~2 s) pulse | ✅ implemented (hardware-unverified) |
| 11 | **Per-axis trim** (`setTune`, ±`MAX_FINETUNE_VALUE`=15 baked into yaw/roll/pitch bytes) | ✔ persisted user trim | ✔ `InputConfig` `trim_yaw/roll/pitch` ±15 applied in the model | ✅ implemented |
| 12 | **Idle keepalive `AA 80 80 00 80 00 CS 55`** ("snap" packet) when motors unlocked, every ~750 ms | ✔ (RESUME state) | ✔ sent every ~750 ms while disarmed (`RC_IDLE_SNAP=true` default) | ✅ implemented (hardware-unverified) |
| 13 | Video start command **`Bv`** → UDP 8080 | ✔ sent **once** at connect | ✔ sent at start + 1 s keepalive | ℹ️ benign divergence (extra `Bv`) |
| 14 | Video **stop command `Bw`** on disconnect/shutdown | ✔ always sent before close | ✔ sent on receiver stop before close | ✅ implemented (hardware-unverified) |
| 15 | **`Bx` — image rotate (180° flip)** via `iCameraRoate()` → UDP 8080 | ✔ button-driven | ✔ `POST /video/camera/rotate`, UI **Rotate feed** | ✅ implemented (hardware-unverified) |
| 16 | **`By` — camera switch** via `iCameraSwitch()` → UDP 8080 | ✔ but **rejected on cameraType 1** (our MJPEG variant) | ✔ `POST /video/camera/switch`, 409 on cameraType 1 | ✅ match (unsupported on our variant) |
| 17 | Camera-type probe: `Bv` → 8-byte reply `55 00 0X 00 00 00 0X 99` (`01`=MJPEG/8-byte, `02`=H264/20-byte) | ✔ selects sendType | ✔ probe reads reply, exposes `camera_type`; non-probe datagram passes through | ✅ implemented |
| 18 | **20-byte frame** (`66 14 R P T Y F … CS 99`, 50 Hz) for cameraType 2, incl. **altitude hold** (`stayHigh` byte 7 bit 0x02) | ✔ separate camera family (H264/H265) | ❌ out of scope (our drone is type 1) | ℹ️ documented, not applicable |
| 19 | **Inbound 8090 status frames** — 8-byte `55 … 99`-family frames parsed by the cmd thread (`cmdSocketEnterance` 0x132764, rule `(b5==b6) != (b4^b3^b2)`, dedupe on b1, state = b2; app maps b2 0 → photo snap, 1 → record trigger) | ✔ parsed → `onSnapRecClick(b2)` → `PlayActivity.snapState` | ❌ we do not listen on 8090 (capture stays client-side, unaffected) | ℹ️ documented; optional observability (§4 item 7) |
| 20 | Photo/record commands to drone | none — app-side snap/record of the received stream (`iCameraRecStart` etc.); the only "snap" wire traffic is the inbound b2 status frame above | ✔ our capture is client-side too | ✅ match |

**Bottom line:** every element of the 8-byte flight protocol that our drone's
variant uses is accounted for and byte-accurate. The previously missing
features (flip `0x08`, trims, idle snap, `Bw` stop, `Bx` rotate, camera probe,
20-tick stop pulse) are implemented behind the gates documented in §9; their
on-drone effects remain hardware-unverified. The two additional TZH apps
cross-checked in §5 introduce no E88-applicable behaviour.

---

## 2. Evidence: `libCamera.so` (Ghidra/REA decompilation)

Socket state machine `udpSocketEnterance` (ARM64, stripped; symbol names from
the binary's own log strings / mangled symbols):

- Two UDP sockets to the hardcoded `192.168.4.153`:
  - `udpSocket` → port **8080** (`sockaddr` bytes `02 00 1f 90`),
    `SO_RCVBUF` 200 000, `SO_KEEPALIVE`;
  - `cmdSocket` → port **8090** (`02 00 1f 9a`), same options.
- State 1: `sendto(video, "Bv", 2)`; wait 50 ms; read **8-byte camera-type
  reply**:
  - `55 00 01 00 00 00 01 99` → `onNotifyCameraType(1)` → 8-byte frames @ 25 Hz
  - `55 00 02 00 00 00 02 99` → `onNotifyCameraType(2)` → 20-byte frames @ 50 Hz
  - timeout/garbage → `onNotifyCameraType(0)` (defaults to the 8-byte path)
- State 2 (running): 50 ms `select`+`recvfrom` on the **video** socket only
  (frames up to 1472 B → `Image::put` → JNI bitmap path). 100 consecutive
  empty polls (≈5 s) → `onNotifyWiFiState(0)` → state 3. **No `Bv` re-send.**
- State 3 (disconnect): `sendto(video, "Bw", 2)` then back to state 0; also
  `"Bw"` is sent once before `close()` on shutdown.
- Command globals (verified bytes at `0x171450`):
  `startCmd="Bv"`, `stopCmd="Bw"`, `rotateCmd="Bx"`, `switchCmd="By"` —
  all 2 bytes, all to the **video port**.
- `Socket::sendCmd` = plain `sendto(cmdSocket, buf, len)` (control port);
  JNI wrapper 0x138b04 = `iCmdSend` (GetByteArrayElements → sendCmd).
- **cmd thread also receives** (`cmdSocketEnterance` 0x132764, verified
  instruction-level): 50 ms `select` + `recvfrom` on 8090; when exactly 8
  bytes arrive and `(b5 == b6) != ((b4 ^ b3 ^ b2) & 0xff)` and `b1` differs
  from the previous `b1` (dedupe), it calls
  `C_Method::onNotifySnapState(b2)` → Java static `Camera.onSnapRecClick(b2)`
  → `IWiFiSnapState` → `PlayActivity.snapState` (`0` → photo snap,
  `1` → record toggle). The helper `parseCmdRecv` (0x132d28) implements the
  identical rule; the separate `Socket::recvCmdData` wrapper itself has no
  callers. So the control port **does** carry drone→app status frames of the
  same `55 … 99` family as the probe reply, at least when a
  drone-side snap/record event occurs.
- JNI `iCameraRoate()` → `writeRotateCmd` (sends `Bx`); `iCameraSwitch()` →
  `writeCameraSwitch` (sends `By`).

## 3. Evidence: Java side (jadx, `com.tzh.wifi.wificam`)

`BaseCmd.java` (6.2.2 ≡ 6.1.8; diff is decompiler cosmetics only):

- `cmdData` init: `66 80 80 00 80 00 CS 99` — throttle byte **0**, cyclic
  **0x80** (byte 3 is throttle/power; 1=roll, 2=pitch, 4=yaw).
- `cmdNewData` (20 B) init: `66 14 80 80 00 80 00…CS 99` (byte 1 = `0x14` = 20,
  frame length marker). Used only when `sendType == 2`.
- `snapData` init: `AA 80 80 00 80 00 CS 55` — the RESUME-state idle packet.
- Pulse clearing (sendType 0/1): takeoff/land/emergency/checkout flags are
  each cleared after **>20** sent frames (counters `isOneKeyFlyCount` etc.),
  i.e. the flag is asserted for ~21 frames ≈ 0.84 s. For sendType 2 the
  threshold is 50 frames (1 s at 50 Hz).
- `setRotate(true/false)` = persistent flag `0x08` in byte 5 (no auto-clear).
- `setNoHeadModle(z)` = flag `0x10`; `setCheckOutFlg()` = flag `0x80` (pulsed).
- `setStayHigh(z)` = 20-byte frame only (byte 7 bit `0x02`), altitude hold.
- `setTune(left, right, center)` = trims; `dealWithYawValue/RollValue/
  PitchValue` add the trim deltas to the axis bytes and sanitise.
- Thread loop: `state==START` → `dealWithStart()` (recompute checksum, send
  8/20-byte frame, sleep 40 ms / 20 ms); `state==RESUME` → `dealWithResume()`
  (send snapData every 25 iterations × 30 ms ≈ 750 ms).

UI wiring (`PlayActivity.java`):

- `btnPlayCheckout` → `ICmd_CheckOutFlg()` **and resets all three trim
  sliders** → 0x80 is the trim-reset/gyro-checkout button (our "calibrate").
- `onDirNotify(...)` (rudder): when a stick is driven to an **extreme**
  (cases 1–4), sets `bRotateActive`, sends `ICmd_SetRotate(true)` and
  schedules a 500 ms timer; a reset runnable recentres the rudders after 2 s
  → **flag `0x08` is the flip/roll stunt trigger on full stick deflection**.
- Sliders → `ICmd_SetTune(...)` with values from `ConfigUtils.getLeftTune/
  getRightTune/getCenterTune` — persisted trims, ±15.
- `btnPlayLock` toggles lock: ON → `ICmd_Start()` (flight control frames),
  OFF → `ICmd_Resume()` (idle `AA…55` packets).
- `btnCameraSwitch` → `iCameraSwitch()` (`By`) **but shows "not supported"
  when `cameraType == 1`** — camera switching is not available on the MJPEG
  variant (our drone).
- `btnPlayRev` → `iCameraRoate()` (`Bx`) — flips the video image orientation.
- `Constants`: `MAX_POW_VALUE = 255` (throttle byte range), `MAX_ACC_H_VALUE
  = 128` (yaw), `MAX_DIR_H_VALUE = MAX_DIR_O_VALUE = 127` (roll/pitch),
  `MAX_FINETUNE_VALUE = 15` (trim).

Stick→byte chain (`Rudder.java`, confirmed 2026-12-30 deep pass):

- **Throttle `0x66`/`0x99` sanitisation happens at the UI layer**:
  `PlayActivity.onAccNotify` bumps the power byte 102→103 / 153→154 before
  `ICmd_AccNotify`. Kestrel's `_sanitize`-on-throttle is therefore
  **stock-accurate** (BaseCmd itself sends `cmdData[3]` raw).
- All four axes get `0xA1 → 0xA3` substituted (byte 161→163, likely legacy
  marker avoidance). Kestrel does not replicate this (≤2-LSB difference at
  ~63 % deflection).
- Centre deadband: `|byte − 128| ≤ CUR_OFFSET_VALUE` snaps yaw/roll/pitch to
  `0x80`; `CUR_OFFSET_VALUE` is 6 / 10 / 15 for speed levels 1 / 2 / 3
  (`btnPlaySpeed` also rescales `MAX_DIR_H/O` 40 / 60 / 128). Kestrel uses a
  fixed full-range mapping (equivalent to the stock speed-3 scale) with its
  own profile/expo shaping; adding the stock deadband would be a feel change,
  not a protocol fix.
- Speech (`command.dic`, pocketsphinx) and hand gestures (`hand.bin`/
  `hand.param`, OpenCV storage XML used by `com.hmx.recognition` /
  `libmain.so`) only **drive the virtual rudder or one-key commands** —
  they introduce no new wire commands.

## 4. Follow-up items identified from the stock app

All six items below were implemented in software in Phase 7 (§9); their
on-drone effects still need hardware verification.

1. **Send `Bw` once on shutdown** (after stopping the control loop, before
   closing the video receiver) — mirrors the stock app's disconnect
   behaviour; may stop the drone's camera stream cleanly. Low risk, one
   `sendto`.
2. **Flip stunt (`0x08`)** — optional stunt command: the stock app sets flag
   `0x08` and holds it for ~2 s (~50 frames at 25 Hz) around a full-stick
   deflection. We implement a gated `flip` command that pulses only the flag
   for 50 ticks (~2 s); whether the drone performs the stunt without the
   companion stick deflection needs hardware verification. Disabled by
   default (`FLIP_ENABLED=false`) as an indoor-safety hazard.
3. **Trims** — persisted yaw/roll/pitch finetune (±15 raw, i.e. ±15/72
   normalised) added to axis bytes before framing. Cheap to add to
   `E88RcModel`; useful if the drone drifts.
4. **Idle packet choice** — consider sending the stock `AA…55` idle frame
   instead of `0x66` idle when disarmed (closer to the original; the drone
   accepts both, so this is cosmetic unless hardware testing says otherwise).
5. **Camera-type probe** — optionally read the first 8 bytes after `Bv` and
   log `55 00 0X …` as `camera_type` in diagnostics (nice observability, no
   behaviour change for our type-1 drone).
6. **Stop pulse length** — the stock app clears land/estop/checkout after
   ~21 frames; `STOP_TICKS` was 50 and is now 20 for fidelity (the drone
   reacts to the rising edge, so this is harmless either way).
7. **Inbound 8090 status listener** (added 2026-12-30 deep pass) — the stock
   app parses 8-byte `55 … 99`-family frames on 8090 (rule in §2) and maps
   state b2 to app-side snap/record triggers. Optional observability only:
   log such frames in the video/RC receiver diagnostics. Wire-inert (receive
   path); decode is implemented in `APKDecompile/scripts/e88_wire_harness.py`
   stage 4 for hardware verification.
8. **Byte parity nuances** (added 2026-12-30 deep pass, hardware-gated) —
   stock quirks we deliberately do not replicate: the `0xA1 → 0xA3`
   axis-byte substitution and the speed-dependent centre deadband
   (`CUR_OFFSET_VALUE` 6/10/15 → snap to `0x80`). Both alter feel/bytes by
   ≤2 LSB and must not be changed without an A/B wire capture on the real
   drone (§3 Stick→byte chain).

## 5. Cross-check: TH+FPV 4.6.1 and HK-8K 4.5.3 (2026-12-30)

Two further APKPure packages were decompiled with jadx 1.5.4 and their
`lib/arm64-v8a/libCamera.so` compared against WiFi_CAM 6.2.2 (copies in
`APKDecompile/apks/native/`; decompiles in `APKDecompile/decompiled/`).

### 5.1 TH+FPV 4.6.1 — same WiFi_CAM family, older wiring

- APK `TH+FPV_4.6.1_APKPure.apk`: manifest package
  `com.tzh.wifi.thfpv.activity`, app label `TH FPV`, version 4.6.1; protocol
  classes remain under `com.tzh.wifi.wificam.*` (`WiFiApp`, `BaseCmd`, ...).
- Native `thfpv_libCamera.so`: same `192.168.4.153`, UDP 8080/8090,
  `BvBwBxBy`, JNI class `com/tzh/wifi/utils/Camera`; `udpSocketEnterance`
  (408 instructions) and `cmdSocketEnterance` (163) are instruction-identical
  to 6.2.2 after normalising addresses, branch targets, and log strings.
- Java `BaseCmd` is semantically identical to 6.2.2 (diff is only variable
  renames, log formatting, and `Ascii.DC4`=20 / `Ascii.DLE`=16 constants):
  same 8-byte and 20-byte frames, checksum sanitising, `AA…55` snap, trims
  ±15, >20-tick pulse counters, and flags.
- Older/less complete wiring: no `ICmd_StayHighModle` in `BaseModel`,
  `WiFiModelImpl`, or `WiFiPresenter` (so the 20-byte altitude-hold byte-7
  bit `0x02` is unreachable), and the native JNI API is older
  (`video_init`/`video_procMjpeg` have fewer arguments; no
  `onNotifyRecvState`).
- E88 relevance: none new — same WiFi_CAM protocol family with less feature
  wiring; no E88 changes adopted.

### 5.2 HK-8K 4.5.3 — sibling app, divergent control semantics

- APK `HK-8K_WiFi_4.5.3_APKPure.apk`: manifest package
  `com.tzh.wifi.lidirc.activity`, app label `HQ-8K_WiFi`, version 4.5.3;
  protocol code lives under `com.tzh.wifi.lidirc.*` and hardcodes the same
  `192.168.4.151` (TCP) / `192.168.4.153` (UDP) addresses.
- Native `hk8k_libCamera.so`: same endpoints, same `BvBwBxBy` command block,
  and `cmdSocketEnterance` is instruction-identical to 6.2.2.
  `udpSocketEnterance` differs in the camera-type handshake: it accepts only
  an exact 8-byte `55 00 01 00 00 00 01 99` (MJPEG) reply; timeout, short
  read, or any other payload logs `cameraType handshake failed, ret=%d` and
  calls `onNotifyCameraType(-1)`. Java `PlayActivity.isRealCameraType` accepts
  only `0` or `1`, so the H264 cameraType-2 family is unsupported here.
- Java `BaseCmd` keeps the 8-byte `66 R P T Y F CS 99` frame, checksum
  sanitising, and `AA 80 80 00 80 00 CS 55` snap (25 × 30 ms ≈ 750 ms), plus
  takeoff/land/emergency/checkout pulses cleared after >20 ticks and rotate
  `0x08`. It removes the 20-byte `sendType`/H264 path and `setStayHigh`
  entirely.
- Flag helpers: HK's UI maps `presentation`→`0x01`, `music`→`0x02`,
  `cannon`→`0x04`, `torsion`→`0x08`, `left_hand_traffic`→`0x10` (existing
  WiFi_CAM flag bits under alternate labels) and adds
  `right_hand_traffic`→`0x20` (not present in WiFi_CAM 6.2.2 or TH+FPV
  4.6.1). `cleanCannon`/`cleanTorsion` exist but have no callers and their
  `isCannon`/`isTorsion` flags are never set.
- **Divergent stick handling** (verified in jadx source and DEX bytecode):
  `onAccNotify(int, int)` ignores its first argument and writes byte 3 =
  `abs(second_arg - 128)`; `onDirNotify(byte, byte)` ignores its second
  argument and writes only byte 4 via `dealWithRollValue(first)`. Bytes 1–2
  stay at `0x80`, and `dealWithYawValue`/`dealWithPitchValue` are unused.
  HK-8K is therefore a sibling product sharing transport/framing, not a
  protocol superset of WiFi_CAM.
- E88 relevance: none adopted. Do not implement `0x20`; there is no evidence
  it applies to our drone, and HK-8K's axis mapping is incompatible with the
  E88/WiFi_CAM four-axis frame layout.

### 5.3 Result for Kestrel E88

Neither app adds a protocol behaviour applicable to our cameraType-1 E88.
The probe in `kestrel_e88/protocol/e88_video.py` already handles the stock
MJPEG reply and passes a non-probe first datagram to the frame reassembler;
no HK-specific commands or flags were added. No code or test changes were
required by this cross-check.

## 6. What we deliberately do NOT adopt

- The 20-byte / 50 Hz H264 family (`sendType 2`), altitude hold `stayHigh`,
  and `By` camera switch: our drone answers the probe as cameraType 1
  (MJPEG) — verified by two live flight sessions.
- HK-8K 4.5.3 (`com.tzh.wifi.lidirc.activity`, label `HQ-8K_WiFi`): the new
  `right_hand_traffic` flag bit `0x20` and its divergent stick-byte mapping;
  it shares only transport/framing with WiFi_CAM (see §5.2). TH+FPV 4.6.1
  adds no E88-relevant behaviour (see §5.1).
- `RC+FPV 1.9.3` (`com.cooingdv.rcfpv`): despite the matching vendor name,
  this app targets the vendor's **newer BL602-based UAV line**:
  `192.168.1.1`, RTSP preview on
  7070, **TCP 5000** control, FTP file access, `bl60xmjpeg` package,
  `FlyController` with gesture/gravity modes. It contains **no** reference to
  `192.168.4.153`, UDP 8080/8090, or the `66…99` frame — it does not speak
  our protocol.

## 7. Other captured variants (context only, not our target)

- `e88pilot/packets/*.pcap` (PCAPdroid, 2025-08): traffic to
  `192.168.28.1:7080` with an outer `cc 5a …` framing wrapping **20-byte
  `66 14 …` frames** — a cameraType-2 style drone behind a serial/WiFi
  bridge. Corroborates the 20-byte variant's existence in the wild but is not
  our drone.
- `e88-reverse-engineering/docs/PROTOCOLO_E88_COMPLETO.md`: documents a
  FLOW-UFO clone (`192.168.1.1`, RTSP 7070, UDP 7099, 21-byte `03 66 …`
  frames, `01 01` heartbeats) — a different product again.
- **Classification confirmed programmatically (2026-12-30)** —
  `APKDecompile/scripts/inspect_pcap.py` (stdlib pcap/pcapng reader) over
  `e88pilot/packets/*.pcap` →
  `APKDecompile/analysis/pcap-variant-report.md`: all datagrams target
  `192.168.28.1:7080` with `cc 5a` outer framing (`cc 5a 01 83 15 66 14 …`
  26-byte and `cc 5a 01 82 02 xx cs` 7-byte heartbeats). **No cameraType-1
  traffic at all** (no 8090 `66…99`/`AA…55`, no 8080 `Bv`/MJPEG, no
  `55 00 01 … 99` probe reply). These captures are therefore **not** a wire
  reference for Kestrel E88; on-drone verification must be live via
  `e88_wire_harness.py` (§8).

## 8. Reproducing this analysis

```bash
# Java decompile (jadx 1.5.4)
cd APKDecompile && JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64 \
  tools/bin/jadx -d decompiled/wificam622 apks/WiFi_CAM_6.2.2_APKPure.apk

# Additional TZH apps cross-checked 2026-12-30
JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64 \
  tools/bin/jadx -d decompiled/thfpv461 apks/TH+FPV_4.6.1_APKPure.apk
JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64 \
  tools/bin/jadx -d decompiled/hk8k453 apks/HK-8K_WiFi_4.5.3_APKPure.apk
# Native libs: wificam_libCamera.so, thfpv_libCamera.so, hk8k_libCamera.so
# (compare with nm -D --defined-only and aarch64-linux-gnu-objdump -d)

# Native decompile (Ghidra headless, 12.1.4/12.2 in lg-47ls4600-re/tools)
$GHIDRA/support/analyzeHeadless /tmp/e88proj e88cam \
  -import APKDecompile/apks/native/wificam_libCamera.so -analysisTimeoutPerFile 600

# Or via the REA MCP server (Ghidra-backed): open_binary + analyze_function
# on 0x132104 (socket state machine), 0x132af8 (sendCmd), 0x132a74/0x1329f0
# (writeCameraSwitch/writeRotateCmd), globals at 0x171450.
# Saved helpers (2026-12-30): APKDecompile/scripts/jni_table.py (JNINativeMethod
# table, relocations applied), show_decomp.py (browse decompile_all output in
# APKDecompile/analysis/wificam_decompiled_core/), inspect_pcap.py (UDP capture
# classification), e88_wire_harness.py (live on-drone wire verification).

# Live wire verification when the E88 AP is available (passive by default;
# --send enables wire activity, --send --flight enables flight-affecting
# stages; see script docstring for the stage list):
python3 APKDecompile/scripts/e88_wire_harness.py --ip <drone-gateway-ip> \
  --send [--flight] --seconds 30
```

## 9. Implementation notes (Phase 7)

All §4 follow-ups were implemented in software and covered by tests in
`tests/test_protocol_discoveries.py`, `tests/test_input_config.py`,
`tests/test_ws_and_api.py` and the fake-drone e2e; none of the on-drone wire
effects have been hardware-verified yet (the drone AP link was unavailable).
The TH+FPV 4.6.1 / HK-8K 4.5.3 cross-check (§5) required no further code
changes.

| Finding | Implementation | Gate / default | Tests |
|---|---|---|---|
| `0x08` flip/roll | `E88RcModel.flip_flag` + `flip()`, controller `flip` command, adapter pulses `FLIP_TICKS = 50` (~2 s) | `FLIP_ENABLED=false` by default; requires armed + own/unowned lease; `/capabilities`, WS and UI flip button follow the flag | Pulse length/flag golden, gating (`flip_disabled`/`disarmed`/`owned_by_other`), wire reach |
| Per-axis trims | `InputConfig.trim_yaw/trim_roll/trim_pitch` (±15, Pydantic bounds), `E88RcModel.set_trims` adds raw offsets in `update()` clamped to 50..200, runtime applies persisted config at startup/update/reset | Persisted, default 0; UI ±15 sliders; reset/export/import cover them | Bounds/validation, model clamp, startup/update/reset wiring, API round-trip |
| `AA…55` idle snap | `E88RcProtocolAdapter.build_idle_snap_packet()` → `AA 80 80 00 80 00 80 55`, `set_armed`/`has_pending_pulses`; controller sends it every ~750 ms (`IDLE_SNAP_INTERVAL_S`, `round(0.75/interval)` ticks) while disarmed unless pulses drain | `RC_IDLE_SNAP=true`; false restores 25 Hz `0x66` idle frames | Golden bytes, cadence + drain unit tests, e2e shut-down |
| Camera-type probe | After `Bv`, adapter waits `PROBE_TIMEOUT_S = 0.2 s` for `55 00 01 … 99` / `55 00 02 … 99`; non-probe first datagram goes to `handle_payload`; result exposed in `/status`, `/video/health`, `/capabilities`, diagnostics callback | Always on; read-only observability (H264 payload family still out of scope) | Parametrised reply parsing, no-reply frame passthrough, e2e fake drone reply |
| `Bw` stop, `Bx` rotate, `By` switch | `E88VideoProtocolAdapter.stop()` sends `Bw` before socket close; `send_video_command()` accepts only `Bw`/`Bx`/`By`; `VideoReceiverService.send_camera_command`; `POST /video/camera/rotate`, `POST /video/camera/switch`; UI **Rotate feed** | `Bw` always; `By` only when probe reports cameraType 2 (409 otherwise, matching the stock app's rejection on MJPEG) | Fake socket records command order, API 200/409 and capabilities tests, e2e observes `Bw` |
| `STOP_TICKS` | 50 → 20 (matches stock ~21-frame clear) | Always | Exact 20-tick pulse test |

Remaining hardware checks are recorded in `docs/plans/checklist.md`
(Phase 7 section): idle-snap acceptance, `Bw` effect, probe timing, `Bx`
orientation, and flip/trim behaviour in flight.

## 10. Deep-pass additions (2026-12-30, REA + full Java audit)

Completed after the initial audit; all findings are integrated above (§1 row
19, §2 cmd-thread RX, §3 stick chain, §4 items 7–8, §7 pcap verdict).

- **Full native coverage** of `wificam_libCamera.so`'s protocol region
  (0x131000–0x138e80, 130 functions decompiled to
  `APKDecompile/analysis/wificam_decompiled_core/`): `JNI_OnLoad` registers
  22 natives on `Mate9_Cooker_Class_Name` = `com/tzh/wifi/utils/Camera`
  (table dump via `scripts/jni_table.py`; exported `iCamera*File*` are AVI
  playback only); `iCmdStart/Resume/Stop` are no-ops (all cadence lives in
  Java `BaseCmd`), `iCmdSend` = `Socket::sendCmd`, video pipeline =
  `udpSocketEnterance` → `Image::put` (1472 B fragments, SOI/EOI scan) →
  `OnImageRecv`; `iYuan*` is the cameraType-2 H264 path (unused on type 1);
  `C_Method` callback table = `OnImageRecv(I[BII)V`, `OnWiFiStateChange(I)V`,
  `OnCameraType(I)V`, static `onSnapRecClick(I)V`.
- **8090 inbound status protocol discovered** (correction of the earlier
  "no status traffic" claim): see §2/§1 row 19.
- **Java P1 audit complete**: `BaseCmd`, `PlayActivity` (full button/flag
  map incl. speed rescale and 2 s speech-move reset), `WiFiPresenter`
  (attach → `iCameraStart`, frame → gesture classify/record queue),
  `WiFiModelImpl`, `Rudder` (stick→byte chain, §3), `DataHandler` (GPU
  filters, not protocol). No further E88 wire gaps found; stock parity
  confirmed for the throttle sanitisation path.
- **P2 assets**: `assets/hand.bin`/`hand.param` = OpenCV storage XML model
  pair (gesture recognition, `com.hmx.recognition`); `assets/sync/{zh,en}-ptm/
  command.dic` = pocketsphinx keyword dictionaries (起飞/降落/停止/向前/向后/
  向左/向右, FLY/LAND/STOP/FORWARD/BACKWARD/LEFT/RIGHT + misrecognition
  variants). App-side features only; no wire impact.
- **P3 version diff**: `APKDecompile/BaseCmd.java` (6.1.8) vs the 6.2.2
  decompile — after normalising `Byte.MIN_VALUE`/whitespace/jadx variable
  names, **zero line differences** (sorted-line-set diff = 0); `Camera.java`
  differs only by jadx cosmetics. The protocol code is unchanged between
  6.1.8 and 6.2.2.
- **P0 verification prep**: `scripts/inspect_pcap.py` +
  `analysis/pcap-variant-report.md` (prior captures classified as a
  different variant, §7) and `scripts/e88_wire_harness.py` (saved live
  verification harness; passive by default, stages mirror the Phase 7
  "not verified" checklist, incl. the new 8090 status-frame listener).
