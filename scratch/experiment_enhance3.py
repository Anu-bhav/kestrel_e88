"""Third tuning pass: fast uint8 base/local-contrast chain around coring.

Chain under test:
  decode (accurate DCT) -> LAB split
  -> base = GaussianBlur(L, sigma) (uint8, fast)
  -> detail = L - base, soft-cored (zero tiny noise, keep texture) * gain
  -> local contrast on base: base + (base - blur(base, local_r)) * local_a
  -> optional CLAHE on base (default off)
  -> luma = base + detail, then mild soft-gated USM
  -> Gaussian blur chroma a/b
  -> LAB2BGR -> accurate JPEG q85 4:2:0
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

from experiment_enhance import N, PIPE, RAW, WALL, WOOD, usm_float

OUT_DIR = Path("/tmp/kestrel_bench/exp5")
OUT_DIR.mkdir(exist_ok=True)


def decode(data: bytes) -> np.ndarray:
    return simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=False, fastupsample=True)


def encode(bgr: np.ndarray, quality: int = 85, colorsub: str = "420") -> bytes:
    return simplejpeg.encode_jpeg(
        bgr, quality=quality, colorspace="BGR", colorsubsampling=colorsub, fastdct=False
    )


def chain(
    data: bytes,
    *,
    sigma: float = 1.6,
    core_lo: float = 1.0,
    core_hi: float = 2.5,
    detail_gain: float = 1.15,
    local_r: float = 16.0,
    local_a: float = 0.25,
    clahe_clip: float = 0.0,
    clahe_mix: float = 0.0,
    usm_r: float = 1.0,
    usm_a: float = 0.25,
    usm_t: float = 8.0,
    chroma_sigma: float = 2.0,
    quality: int = 85,
    colorsub: str = "420",
) -> bytes:
    bgr = decode(data)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    luma_u8, a_ch, b_ch = cv2.split(lab)

    # 1. Smooth base layer (uint8 Gaussian is very fast even at larger sigma).
    base_u8 = cv2.GaussianBlur(luma_u8, (0, 0), sigma)
    base_f = base_u8.astype(np.float32)
    detail = luma_u8.astype(np.float32) - base_f

    # 2. Soft noise coring: zero tiny detail (grain/JPEG noise), keep texture.
    if core_hi > core_lo > 0:
        gate = np.clip((np.abs(detail) - core_lo) / (core_hi - core_lo), 0.0, 1.0)
        detail *= gate
    elif core_lo > 0:
        detail = np.sign(detail) * np.maximum(np.abs(detail) - core_lo, 0.0)
    detail *= detail_gain

    # 3. Local contrast on the smooth base only (halo-free at low amount).
    if local_a > 0 and local_r > 0:
        base_blur = cv2.GaussianBlur(base_u8, (0, 0), local_r)
        base_f = base_f + (base_f - base_blur.astype(np.float32)) * local_a

    # 4. Optional CLAHE on base (off by default after live testing showed
    # tile-histogram banding/flicker on flat walls).
    if clahe_clip > 0 and clahe_mix > 0:
        clahe = cv2.createCLAHE(clipLimit=clahe_clip, tileGridSize=(8, 8))
        enh = clahe.apply(np.clip(base_f, 0, 255).astype(np.uint8)).astype(np.float32)
        base_f = base_f + (enh - base_f) * clahe_mix

    # 5. Recombine + mild soft-gated unsharp mask.
    luma_f = base_f + detail
    luma_f = usm_float(luma_f, usm_r, usm_a, usm_t)
    luma_out = np.clip(luma_f, 0, 255).astype(np.uint8)

    # 6. Chroma cleanup.
    if chroma_sigma > 0:
        a_ch = cv2.GaussianBlur(a_ch, (0, 0), chroma_sigma)
        b_ch = cv2.GaussianBlur(b_ch, (0, 0), chroma_sigma)

    out = cv2.cvtColor(cv2.merge([luma_out, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    return encode(out, quality, colorsub)


def measure(label: str, fn, render: bool = False, render_frames=(0, 15, 30)):
    for i in range(3):
        fn(RAW[i])
    times = []
    outs = []
    for data in RAW:
        t0 = time.perf_counter()
        out = fn(data)
        times.append((time.perf_counter() - t0) * 1000.0)
        outs.append(out)
    s = sorted(times)

    wall_l, wall_a, wall_b, woods, grads = [], [], [], [], []
    for out in outs:
        bgr = decode(out)
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        wall_l.append(gray[WALL].astype(np.float32))
        woods.append(gray[WOOD].astype(np.float32))
        grads.append(float(np.abs(np.diff(gray[PIPE].astype(np.float32), axis=1)).max()))
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        wall_a.append(lab[WALL][:, :, 1].astype(np.float32))
        wall_b.append(lab[WALL][:, :, 2].astype(np.float32))

    wall_stack = np.stack(wall_l)
    wall_t = float(wall_stack.std(axis=0).mean())
    wall_s = float(np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in wall_stack]))
    wall_ct = float(max(np.stack(wall_a).std(axis=0).mean(), np.stack(wall_b).std(axis=0).mean()))
    wood_lap = float(np.mean([cv2.Laplacian(w, cv2.CV_32F).var() for w in woods]))
    maxgrad = float(np.mean(grads))
    size = statistics.fmean(len(o) for o in outs)
    print(
        f"{label:44s} mean={statistics.fmean(s):5.2f} p95={s[int(0.95 * (N - 1))]:5.2f} ms "
        f"bytes={size:6.0f} | wall_t={wall_t:4.2f} wall_s={wall_s:4.2f} wall_ct={wall_ct:4.2f} "
        f"wood_lap={wood_lap:6.1f} maxgrad={maxgrad:4.0f}",
        flush=True,
    )
    if render:
        for idx in render_frames:
            (OUT_DIR / f"{label}__f{idx:03d}.jpg").write_bytes(outs[idx])
    return dict(
        label=label,
        wall_t=wall_t,
        wall_s=wall_s,
        wall_ct=wall_ct,
        wood_lap=wood_lap,
        maxgrad=maxgrad,
        mean=statistics.fmean(s),
        bytes=size,
    )


if __name__ == "__main__":
    print("RAW: wall_t=1.15 wall_s=1.75 wall_ct=1.43 wood_lap=54.3 maxgrad=47 bytes=22938")
    print("-" * 155, flush=True)
    cands = {
        "A_s16_c10_25_g115_l16a25_u25t8": lambda d: chain(d),
        "B_no_local_s16_c10_25_g115_u25t8": lambda d: chain(d, local_a=0.0),
        "C_s16_c10_25_g115_l16a20_u25t8": lambda d: chain(d, local_a=0.20),
        "D_s16_c10_25_g115_l20a25_u25t8": lambda d: chain(d, local_r=20.0, local_a=0.25),
        "E_s16_c10_25_g115_l16a30_u25t8": lambda d: chain(d, local_a=0.30),
        "F_s16_c10_25_g115_l16a25_u30t8": lambda d: chain(d, usm_a=0.30),
        "G_s16_c10_25_g115_l16a25_u25t10": lambda d: chain(d, usm_t=10.0),
        "H_s16_c10_25_g125_l16a25_u20t8": lambda d: chain(d, detail_gain=1.25, usm_a=0.20),
        "I_s18_c10_25_g115_l16a25_u25t8": lambda d: chain(d, sigma=1.8),
        "J_s20_c10_25_g115_l16a25_u25t8": lambda d: chain(d, sigma=2.0),
        "K_s16_c12_30_g115_l16a25_u25t8": lambda d: chain(d, core_lo=1.2, core_hi=3.0),
        "L_s16_c10_25_g115_l16a25_u25t8_ch25": lambda d: chain(d, chroma_sigma=2.5),
        "M_s16_c10_25_g115_l16a25_u25t8_q88": lambda d: chain(d, quality=88),
        "N_s16_c10_25_g115_l16a25_u25t8_444": lambda d: chain(d, colorsub="444"),
        "O_s16_c10_25_g110_l16a25_u25t8_ch15": lambda d: chain(
            d, detail_gain=1.10, chroma_sigma=1.5
        ),
        "P_s14_c10_25_g115_l16a25_u25t8": lambda d: chain(d, sigma=1.4),
        "Q_no_local_c10_25_g110_u30t8": lambda d: chain(
            d, core_lo=1.0, core_hi=2.5, detail_gain=1.10, local_a=0.0, usm_a=0.30, usm_t=8.0
        ),
        "R_s16_c10_25_g115_l24a25_u25t8": lambda d: chain(d, local_r=24.0),
    }
    for label, fn in cands.items():
        measure(
            label,
            fn,
            render=label
            in {
                "A_s16_c10_25_g115_l16a25_u25t8",
                "B_no_local_s16_c10_25_g115_u25t8",
                "C_s16_c10_25_g115_l16a20_u25t8",
                "E_s16_c10_25_g115_l16a30_u25t8",
                "H_s16_c10_25_g125_l16a25_u20t8",
                "I_s18_c10_25_g115_l16a25_u25t8",
                "K_s16_c12_30_g115_l16a25_u25t8",
                "R_s16_c10_25_g115_l24a25_u25t8",
            },
        )
