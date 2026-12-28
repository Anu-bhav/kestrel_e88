"""Second tuning pass: isolate CLAHE behaviour and refine the coring chain.

Tests:
  * 8-bit vs 16-bit (float) CLAHE on a smoothed base, with low mix/clip
  * no-CLAHE coring chains with sigma/core/detail-gain/USM/local-contrast sweep
  * chroma smoothing and 4:4:4 encode
Run on 45 live E88 frames (every 3rd), same metrics as experiment_enhance.py.
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

from experiment_enhance import (
    N,
    PIPE,
    RAW,
    WALL,
    WOOD,
    decode,
    encode,
    usm8,
    usm_float,
    simple_chain,
)

OUT_DIR = Path("/tmp/kestrel_bench/exp4")
OUT_DIR.mkdir(exist_ok=True)


def chain(
    data: bytes,
    *,
    sigma: float = 1.5,
    core_lo: float = 1.0,
    core_hi: float = 2.5,
    detail_gain: float = 1.0,
    clahe_clip: float = 0.0,
    clahe_mix: float = 0.0,
    clahe16: bool = True,
    local_r: float = 0.0,
    local_a: float = 0.0,
    usm_r: float = 1.0,
    usm_a: float = 0.30,
    usm_t: float = 8.0,
    chroma_sigma: float = 1.5,
    colorsub: str = "420",
    quality: int = 85,
    global_gain: float = 1.0,
) -> bytes:
    bgr = decode(data)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    luma_u8, a_ch, b_ch = cv2.split(lab)

    base_f = cv2.GaussianBlur(luma_u8.astype(np.float32), (0, 0), sigma)
    detail = luma_u8.astype(np.float32) - base_f
    gate = np.clip((np.abs(detail) - core_lo) / max(1e-3, core_hi - core_lo), 0.0, 1.0)
    detail = detail * gate * detail_gain

    # Optional local contrast on the smooth base (large-radius USM, halo-free
    # at low amount) before CLAHE so both contribute local contrast.
    if local_a > 0 and local_r > 0:
        base_blur = cv2.GaussianBlur(base_f, (0, 0), local_r)
        base_f = base_f + (base_f - base_blur) * local_a

    # Optional CLAHE on the base layer only.
    if clahe_clip > 0 and clahe_mix > 0:
        if clahe16:
            clahe = cv2.createCLAHE(clipLimit=clahe_clip, tileGridSize=(8, 8))
            base16 = np.clip(base_f * 257.0, 0, 65535).astype(np.uint16)
            enh = clahe.apply(base16).astype(np.float32) / 257.0
        else:
            clahe = cv2.createCLAHE(clipLimit=clahe_clip, tileGridSize=(8, 8))
            enh = clahe.apply(np.clip(base_f, 0, 255).astype(np.uint8)).astype(np.float32)
        base_f = base_f + (enh - base_f) * clahe_mix

    luma_f = base_f + detail
    if global_gain != 1.0:
        luma_f = 128.0 + (luma_f - 128.0) * global_gain
    luma_f = usm_float(luma_f, usm_r, usm_a, usm_t)
    luma_out = np.clip(luma_f, 0, 255).astype(np.uint8)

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
        f"{label:42s} mean={statistics.fmean(s):5.2f} p95={s[int(0.95 * (N - 1))]:5.2f} ms "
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
    print("-" * 150, flush=True)
    cands = {
        # CLAHE 8-bit vs 16-bit on smoothed base
        "C8_s15_cl1.5_m70": lambda d: chain(
            d, clahe_clip=1.5, clahe_mix=0.7, clahe16=False, usm_a=0.25, usm_t=8
        ),
        "C16_s15_cl1.5_m70": lambda d: chain(
            d, clahe_clip=1.5, clahe_mix=0.7, clahe16=True, usm_a=0.25, usm_t=8
        ),
        "C16_s15_cl2.0_m70": lambda d: chain(
            d, clahe_clip=2.0, clahe_mix=0.7, clahe16=True, usm_a=0.25, usm_t=8
        ),
        "C16_s20_cl2.0_m70": lambda d: chain(
            d, sigma=2.0, clahe_clip=2.0, clahe_mix=0.7, clahe16=True, usm_a=0.25, usm_t=8
        ),
        "C16_s15_cl2.0_m40": lambda d: chain(
            d, clahe_clip=2.0, clahe_mix=0.4, clahe16=True, usm_a=0.25, usm_t=8
        ),
        "C16_s15_cl1.0_m60": lambda d: chain(
            d, clahe_clip=1.0, clahe_mix=0.6, clahe16=True, usm_a=0.25, usm_t=8
        ),
        # No CLAHE baseline
        "N_s15_c10_25_g1.0_u30t8": lambda d: chain(d, usm_a=0.30, usm_t=8),
        "N_s15_c10_25_g1.0_local_r12_a15": lambda d: chain(
            d, local_r=12, local_a=0.15, usm_a=0.30, usm_t=8
        ),
        "N_s15_c10_25_g1.0_local_r16_a25": lambda d: chain(
            d, local_r=16, local_a=0.25, usm_a=0.30, usm_t=8
        ),
        "N_s15_c10_25_g1.0_local_r20_a35": lambda d: chain(
            d, local_r=20, local_a=0.35, usm_a=0.30, usm_t=8
        ),
        # Coring / sigma / gain sweep, no CLAHE, local contrast
        "N_s12_c10_25_g1.0_local_r16_a25": lambda d: chain(
            d, sigma=1.2, local_r=16, local_a=0.25, usm_a=0.30, usm_t=8
        ),
        "N_s18_c10_25_g1.0_local_r16_a25": lambda d: chain(
            d, sigma=1.8, local_r=16, local_a=0.25, usm_a=0.30, usm_t=8
        ),
        "N_s15_c10_25_g1.15_local_r16_a25": lambda d: chain(
            d, detail_gain=1.15, local_r=16, local_a=0.25, usm_a=0.25, usm_t=8
        ),
        "N_s15_c10_25_g1.25_local_r16_a25": lambda d: chain(
            d, detail_gain=1.25, local_r=16, local_a=0.25, usm_a=0.20, usm_t=8
        ),
        "N_s15_c12_30_g1.0_local_r16_a25": lambda d: chain(
            d, core_lo=1.2, core_hi=3.0, local_r=16, local_a=0.25, usm_a=0.30, usm_t=8
        ),
        "N_s15_c08_20_g1.0_local_r16_a25": lambda d: chain(
            d, core_lo=0.8, core_hi=2.0, local_r=16, local_a=0.25, usm_a=0.30, usm_t=8
        ),
        "N_s15_c10_25_g1.10_local_r16_a25_u20t10": lambda d: chain(
            d, detail_gain=1.10, local_r=16, local_a=0.25, usm_a=0.20, usm_t=10
        ),
        "N_s15_c10_25_g1.10_local_r16_a25_g1.04": lambda d: chain(
            d, detail_gain=1.10, local_r=16, local_a=0.25, usm_a=0.25, usm_t=8, global_gain=1.04
        ),
        "N_s15_c10_25_g1.10_local_r16_a25_ch2.2": lambda d: chain(
            d, detail_gain=1.10, local_r=16, local_a=0.25, usm_a=0.25, usm_t=8, chroma_sigma=2.2
        ),
        "N_s15_c10_25_g1.10_local_r16_a25_444": lambda d: chain(
            d, detail_gain=1.10, local_r=16, local_a=0.25, usm_a=0.25, usm_t=8, colorsub="444"
        ),
        "N_s15_c10_25_g1.10_local_r16_a25_q88": lambda d: chain(
            d, detail_gain=1.10, local_r=16, local_a=0.25, usm_a=0.25, usm_t=8, quality=88
        ),
        "C16_s15_cl1.5_m40_local_r16_a20": lambda d: chain(
            d,
            clahe_clip=1.5,
            clahe_mix=0.4,
            clahe16=True,
            local_r=16,
            local_a=0.20,
            detail_gain=1.1,
            usm_a=0.25,
            usm_t=8,
        ),
    }
    render_set = {
        "C16_s15_cl1.5_m70",
        "C16_s15_cl2.0_m40",
        "N_s15_c10_25_g1.0_u30t8",
        "N_s15_c10_25_g1.0_local_r16_a25",
        "N_s15_c10_25_g1.0_local_r20_a35",
        "N_s15_c10_25_g1.15_local_r16_a25",
        "N_s15_c10_25_g1.10_local_r16_a25_u20t10",
        "N_s15_c12_30_g1.0_local_r16_a25",
        "C16_s15_cl1.5_m40_local_r16_a20",
    }
    for label, fn in cands.items():
        measure(label, fn, render=label in render_set)
