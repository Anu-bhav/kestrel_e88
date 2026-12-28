"""Fifth tuning pass: refine the no-CLAHE base/detail coring chain.

Finalists are judged on 45 live frames:
  wall_t <= raw and wall_s <= raw (cleaner flat wall, no temporal flicker)
  wall_ct <= raw (less colour noise)
  wood_lap > raw (more real texture, not halos)
  maxgrad modestly above raw
  processing well under the 40-45 ms frame interval, JPEG ~raw size.
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

from experiment_enhance import N, PIPE, RAW, WALL, WOOD, usm_float

OUT_DIR = Path("/tmp/kestrel_bench/exp7")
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
    global_gain: float = 1.04,
    clahe_clip: float = 0.0,
    clahe_mix: float = 0.8,
    usm_r: float = 1.0,
    usm_a: float = 0.25,
    usm_t: float = 8.0,
    chroma_sigma: float = 2.0,
    quality: int = 85,
) -> bytes:
    bgr = decode(data)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    luma_u8, a_ch, b_ch = cv2.split(lab)

    base = cv2.GaussianBlur(luma_u8, (0, 0), sigma)
    base_f = base.astype(np.float32)
    detail = luma_u8.astype(np.float32) - base_f

    # Soft coring: zero tiny detail (sensor/JPEG grain), keep real texture.
    gate = np.clip((np.abs(detail) - core_lo) / max(1e-3, core_hi - core_lo), 0.0, 1.0)
    detail = detail * gate * detail_gain

    # Optional CLAHE on the smooth base (off by default; kept configurable).
    if clahe_clip > 0 and clahe_mix > 0:
        clahe = cv2.createCLAHE(clipLimit=clahe_clip, tileGridSize=(8, 8))
        enh = clahe.apply(base).astype(np.float32)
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
    return encode(out, quality)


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
    wall_means, wood_means = [], []
    for out in outs:
        bgr = decode(out)
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        wall_l.append(gray[WALL].astype(np.float32))
        woods.append(gray[WOOD].astype(np.float32))
        wall_means.append(float(gray[WALL].mean()))
        wood_means.append(float(gray[WOOD].mean()))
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
        f"wood_lap={wood_lap:6.1f} maxgrad={maxgrad:4.0f} "
        f"wall_mean={statistics.fmean(wall_means):5.1f} wood_mean={statistics.fmean(wood_means):5.1f}",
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
        p95=s[int(0.95 * (N - 1))],
        bytes=size,
    )


if __name__ == "__main__":
    print(
        "RAW: wall_t=1.15 wall_s=1.75 wall_ct=1.43 wood_lap=54.3 maxgrad=47 wall_mean=165.0 wood_mean=133.4 bytes=22938"
    )
    print("-" * 160, flush=True)
    cands = {
        "F_g115_gg104_u25t8": lambda d: chain(d),
        "F_g115_gg100_u25t8": lambda d: chain(d, global_gain=1.0),
        "F_g115_gg103_u25t8": lambda d: chain(d, global_gain=1.03),
        "F_g115_gg105_u25t8": lambda d: chain(d, global_gain=1.05),
        "F_g120_gg104_u20t8": lambda d: chain(d, detail_gain=1.20, usm_a=0.20),
        "F_g120_gg104_u25t8": lambda d: chain(d, detail_gain=1.20, usm_a=0.25),
        "F_g125_gg104_u20t8": lambda d: chain(d, detail_gain=1.25, usm_a=0.20),
        "F_g125_gg104_u15t8": lambda d: chain(d, detail_gain=1.25, usm_a=0.15),
        "F_s14_g120_gg104_u20t8": lambda d: chain(d, sigma=1.4, detail_gain=1.20, usm_a=0.20),
        "F_s18_g120_gg104_u20t8": lambda d: chain(d, sigma=1.8, detail_gain=1.20, usm_a=0.20),
        "F_c12_30_g120_gg104_u20t8": lambda d: chain(
            d, core_lo=1.2, core_hi=3.0, detail_gain=1.20, usm_a=0.20
        ),
        "F_c08_20_g120_gg104_u20t8": lambda d: chain(
            d, core_lo=0.8, core_hi=2.0, detail_gain=1.20, usm_a=0.20
        ),
        "F_g120_gg104_u20t8_ch25": lambda d: chain(
            d, detail_gain=1.20, usm_a=0.20, chroma_sigma=2.5
        ),
        "F_g120_gg104_u20t8_ch30": lambda d: chain(
            d, detail_gain=1.20, usm_a=0.20, chroma_sigma=3.0
        ),
        "F_g120_gg104_u20t10": lambda d: chain(d, detail_gain=1.20, usm_a=0.20, usm_t=10.0),
        "F_g120_gg104_u0t0": lambda d: chain(d, detail_gain=1.20, usm_a=0.0, usm_t=0.0),
        "F_g130_gg104_u15t8": lambda d: chain(d, detail_gain=1.30, usm_a=0.15),
        "F_clahe1.5_g120_gg104_u20t8": lambda d: chain(
            d, clahe_clip=1.5, detail_gain=1.20, usm_a=0.20
        ),
    }
    render_set = {
        "F_g115_gg104_u25t8",
        "F_g120_gg104_u20t8",
        "F_g125_gg104_u20t8",
        "F_g120_gg104_u20t10",
        "F_c12_30_g120_gg104_u20t8",
        "F_clahe1.5_g120_gg104_u20t8",
    }
    for label, fn in cands.items():
        measure(label, fn, render=label in render_set)
