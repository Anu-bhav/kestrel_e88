"""Fourth tuning pass: structure-masked CLAHE on the smooth base layer.

CLAHE amplified flat-wall grain/tile banding when applied globally.  Here the
CLAHE delta is weighted by a local-structure mask computed from the clean
base, so textured areas (wood, pipes, edges) get local contrast while flat
areas are left to the cored base.  Compare against no-CLAHE and plain CLAHE.
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

from experiment_enhance import N, PIPE, RAW, WALL, WOOD, usm_float

OUT_DIR = Path("/tmp/kestrel_bench/exp6")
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
    clahe_clip: float = 2.0,
    clahe_mix: float = 0.8,
    mask_mode: str = "masked",  # "off" | "plain" | "masked"
    mask_lo: float = 1.5,
    mask_hi: float = 4.0,
    mask_pre_blur: float = 0.8,
    mask_avg_sigma: float = 2.0,
    usm_r: float = 1.0,
    usm_a: float = 0.25,
    usm_t: float = 8.0,
    chroma_sigma: float = 2.0,
    quality: int = 85,
) -> bytes:
    bgr = decode(data)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    luma_u8, a_ch, b_ch = cv2.split(lab)

    base_u8 = cv2.GaussianBlur(luma_u8, (0, 0), sigma)
    base_f = base_u8.astype(np.float32)
    detail = luma_u8.astype(np.float32) - base_f
    gate = np.clip((np.abs(detail) - core_lo) / max(1e-3, core_hi - core_lo), 0.0, 1.0)
    detail = detail * gate * detail_gain

    if clahe_clip > 0 and mask_mode != "off":
        clahe = cv2.createCLAHE(clipLimit=clahe_clip, tileGridSize=(8, 8))
        clahe_f = clahe.apply(base_u8).astype(np.float32)
        if mask_mode == "plain":
            base_f = base_f + (clahe_f - base_f) * clahe_mix
        else:
            smooth = cv2.GaussianBlur(base_u8, (0, 0), mask_pre_blur)
            gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3)
            gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3)
            mag = cv2.magnitude(gx, gy)
            avg = cv2.GaussianBlur(mag, (0, 0), mask_avg_sigma)
            weight = np.clip((avg - mask_lo) / max(1e-3, mask_hi - mask_lo), 0.0, 1.0)
            # Soften the mask a little so transitions are not visible.
            weight = cv2.GaussianBlur(weight, (0, 0), 1.5)
            alpha = weight * clahe_mix
            base_f = base_f + (clahe_f - base_f) * alpha

    luma_f = base_f + detail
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
        bytes=size,
    )


def mask_diagnostics():
    """Print mask coverage on wall vs wood for a middle frame."""
    bgr = decode(RAW[15])
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    luma = cv2.split(lab)[0]
    base = cv2.GaussianBlur(luma, (0, 0), 1.6)
    smooth = cv2.GaussianBlur(base, (0, 0), 0.8)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    avg = cv2.GaussianBlur(mag, (0, 0), 2.0)
    for lo, hi in ((1.0, 3.0), (1.5, 4.0), (2.0, 5.0), (2.5, 6.0)):
        w = np.clip((avg - lo) / (hi - lo), 0.0, 1.0)
        print(
            f"mask lo={lo} hi={hi}: wall_mean={w[WALL].mean():.3f} wall_p95={np.percentile(w[WALL], 95):.3f} "
            f"wood_mean={w[WOOD].mean():.3f} wood_p90={np.percentile(w[WOOD], 90):.3f} "
            f"pipe_mean={w[PIPE].mean():.3f}"
        )


if __name__ == "__main__":
    mask_diagnostics()
    print(
        "RAW: wall_t=1.15 wall_s=1.75 wall_ct=1.43 wood_lap=54.3 maxgrad=47 wall_mean=165.0 wood_mean=133.4 bytes=22938"
    )
    print("-" * 160, flush=True)
    cands = {
        "off_clahe0": lambda d: chain(d, mask_mode="off"),
        "plain_cl1.5_m80": lambda d: chain(d, clahe_clip=1.5, clahe_mix=0.8, mask_mode="plain"),
        "plain_cl2.0_m70": lambda d: chain(d, clahe_clip=2.0, clahe_mix=0.7, mask_mode="plain"),
        "mask_cl1.5_m80_lo10_hi30": lambda d: chain(
            d, clahe_clip=1.5, clahe_mix=0.8, mask_lo=1.0, mask_hi=3.0
        ),
        "mask_cl2.0_m80_lo10_hi30": lambda d: chain(
            d, clahe_clip=2.0, clahe_mix=0.8, mask_lo=1.0, mask_hi=3.0
        ),
        "mask_cl2.0_m80_lo15_hi40": lambda d: chain(
            d, clahe_clip=2.0, clahe_mix=0.8, mask_lo=1.5, mask_hi=4.0
        ),
        "mask_cl2.0_m100_lo15_hi40": lambda d: chain(
            d, clahe_clip=2.0, clahe_mix=1.0, mask_lo=1.5, mask_hi=4.0
        ),
        "mask_cl2.5_m90_lo15_hi40": lambda d: chain(
            d, clahe_clip=2.5, clahe_mix=0.9, mask_lo=1.5, mask_hi=4.0
        ),
        "mask_cl2.0_m80_lo20_hi50": lambda d: chain(
            d, clahe_clip=2.0, clahe_mix=0.8, mask_lo=2.0, mask_hi=5.0
        ),
        "mask_cl2.0_m100_lo20_hi50": lambda d: chain(
            d, clahe_clip=2.0, clahe_mix=1.0, mask_lo=2.0, mask_hi=5.0
        ),
        "mask_cl2.0_m90_lo25_hi60": lambda d: chain(
            d, clahe_clip=2.0, clahe_mix=0.9, mask_lo=2.5, mask_hi=6.0
        ),
        "mask_cl1.5_m90_lo20_hi50": lambda d: chain(
            d, clahe_clip=1.5, clahe_mix=0.9, mask_lo=2.0, mask_hi=5.0
        ),
        "mask_cl2.0_m90_lo20_hi50_avg3": lambda d: chain(
            d, clahe_clip=2.0, clahe_mix=0.9, mask_lo=2.0, mask_hi=5.0, mask_avg_sigma=3.0
        ),
        "mask_cl2.0_m90_lo20_hi50_g10": lambda d: chain(
            d, clahe_clip=2.0, clahe_mix=0.9, mask_lo=2.0, mask_hi=5.0, detail_gain=1.0
        ),
        "mask_cl2.0_m90_lo20_hi50_u30": lambda d: chain(
            d, clahe_clip=2.0, clahe_mix=0.9, mask_lo=2.0, mask_hi=5.0, usm_a=0.30
        ),
        "mask_cl2.5_m100_lo25_hi60": lambda d: chain(
            d, clahe_clip=2.5, clahe_mix=1.0, mask_lo=2.5, mask_hi=6.0
        ),
    }
    render_set = {
        "off_clahe0",
        "plain_cl1.5_m80",
        "mask_cl2.0_m80_lo15_hi40",
        "mask_cl2.0_m80_lo20_hi50",
        "mask_cl2.0_m90_lo25_hi60",
        "mask_cl2.5_m100_lo25_hi60",
    }
    for label, fn in cands.items():
        measure(label, fn, render=label in render_set)
