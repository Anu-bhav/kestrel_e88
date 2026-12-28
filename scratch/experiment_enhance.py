"""Evaluate candidate enhancement chains on multiple real E88 live frames.

The old defaults (bilateral -> CLAHE clip 2.0 -> USM 0.55 @ threshold 2)
looked clearly grainier than raw on the flat wall and put halos around the
pipe/outlet/wood slats.  This script compares tuned simple chains against a
base/detail split chain (denoise base, core detail noise, CLAHE on the smooth
base, then mild gated sharpening) using 45 real frames (every 3rd of 133).

Metrics are computed on decoded output frames:
  wall_t       temporal std on flat wall (flicker/grain; lower is cleaner)
  wall_s       spatial Laplacian std on wall (spatial grain; lower is cleaner)
  wall_ct      temporal std of chroma (a/b) on wall (colour noise)
  wood_lap     Laplacian variance on wood (texture/detail; higher is crisper)
  maxgrad      mean max horizontal gradient in pipe region (edge strength)
  bytes        mean JPEG size
  mean/p95     per-frame processing time in ms (decode + chain + encode)
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

ROOT = Path("/tmp/kestrel_bench")
FILES = sorted((ROOT / "live_raw").glob("frame_*.jpg"))[::3]
RAW = [f.read_bytes() for f in FILES]
N = len(RAW)

WALL = (slice(40, 330), slice(20, 140))
WOOD = (slice(110, 350), slice(380, 620))
PIPE = (slice(20, 200), slice(120, 300))

OUT_DIR = ROOT / "exp3"
OUT_DIR.mkdir(exist_ok=True)
SHEET_DIR = Path("/mnt/c/Users/User/AppData/Local/Temp/opencode")


def decode(data: bytes) -> np.ndarray:
    return simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=True, fastupsample=True)


def encode(bgr: np.ndarray, quality: int = 85, colorsub: str = "420") -> bytes:
    return simplejpeg.encode_jpeg(
        bgr, quality=quality, colorspace="BGR", colorsubsampling=colorsub, fastdct=True
    )


def usm8(luma: np.ndarray, radius: float, amount: float, threshold: int) -> np.ndarray:
    if amount <= 0:
        return luma
    blurred = cv2.GaussianBlur(luma, (0, 0), radius)
    sharpened = cv2.addWeighted(luma, 1.0 + amount, blurred, -amount, 0)
    if threshold <= 0:
        return sharpened
    mask = cv2.absdiff(sharpened, luma) >= threshold
    return np.where(mask, sharpened, luma).astype(np.uint8)


def usm_float(luma: np.ndarray, radius: float, amount: float, threshold: float) -> np.ndarray:
    if amount <= 0:
        return luma
    blurred = cv2.GaussianBlur(luma, (0, 0), radius)
    sharpened = luma + (luma - blurred) * amount
    if threshold <= 0:
        return sharpened
    delta = np.abs(sharpened - luma)
    # Soft gate so low-contrast noise is not sharpened while edges sharpen fully.
    weight = np.clip((delta - threshold * 0.5) / max(1e-3, threshold * 0.5), 0.0, 1.0)
    return luma + (sharpened - luma) * weight


# ---------------------------------------------------------------------------
# Chain builders
# ---------------------------------------------------------------------------


def simple_chain(
    data: bytes,
    *,
    d: int = 7,
    sc: float = 20,
    ss: float = 5,
    clahe_clip: float = 0.6,
    usm_r: float = 1.0,
    usm_a: float = 0.35,
    usm_t: int = 8,
    chroma_sigma: float = 1.5,
    quality: int = 85,
) -> bytes:
    bgr = decode(data)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    luma, a_ch, b_ch = cv2.split(lab)
    luma = cv2.bilateralFilter(luma, d, sc, ss)
    if clahe_clip > 0:
        clahe = cv2.createCLAHE(clipLimit=clahe_clip, tileGridSize=(8, 8))
        luma = clahe.apply(luma)
    luma = usm8(luma, usm_r, usm_a, usm_t)
    if chroma_sigma > 0:
        a_ch = cv2.GaussianBlur(a_ch, (0, 0), chroma_sigma)
        b_ch = cv2.GaussianBlur(b_ch, (0, 0), chroma_sigma)
    out = cv2.cvtColor(cv2.merge([luma, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    return encode(out, quality)


def split_chain(
    data: bytes,
    *,
    base_filter: str = "gauss",
    gauss_sigma: float = 1.5,
    d: int = 7,
    sc: float = 25,
    ss: float = 7,
    core_lo: float = 1.0,
    core_hi: float = 2.5,
    detail_gain: float = 1.0,
    clahe_clip: float = 2.0,
    clahe_mix: float = 0.7,
    usm_r: float = 1.0,
    usm_a: float = 0.25,
    usm_t: float = 8.0,
    chroma_sigma: float = 1.5,
    quality: int = 85,
) -> bytes:
    bgr = decode(data)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    luma_u8, a_ch, b_ch = cv2.split(lab)

    # Base layer: smooth regions (noise removed), edges preserved.
    if base_filter == "gauss":
        base = cv2.GaussianBlur(luma_u8, (0, 0), gauss_sigma)
    elif base_filter == "bilat":
        base = cv2.bilateralFilter(luma_u8, d, sc, ss)
    elif base_filter == "median":
        base = cv2.medianBlur(luma_u8, 5)
        base = cv2.GaussianBlur(base, (0, 0), 0.8)
    else:
        raise ValueError(base_filter)

    base_f = base.astype(np.float32)
    detail = luma_u8.astype(np.float32) - base_f
    # Noise coring: zero tiny detail (sensor/JPEG grain), keep real texture.
    if core_hi > core_lo > 0:
        gate = np.clip((np.abs(detail) - core_lo) / (core_hi - core_lo), 0.0, 1.0)
        detail = detail * gate
    elif core_lo > 0:
        detail = np.sign(detail) * np.maximum(np.abs(detail) - core_lo, 0.0)
    detail *= detail_gain

    # Local contrast on the smooth base only, so CLAHE cannot amplify grain.
    if clahe_clip > 0 and clahe_mix > 0:
        clahe = cv2.createCLAHE(clipLimit=clahe_clip, tileGridSize=(8, 8))
        enhanced_base = clahe.apply(base).astype(np.float32)
        base_f = base_f + (enhanced_base - base_f) * clahe_mix

    luma_f = base_f + detail
    luma_f = usm_float(luma_f, usm_r, usm_a, usm_t)
    luma_out = np.clip(luma_f, 0, 255).astype(np.uint8)

    if chroma_sigma > 0:
        a_ch = cv2.GaussianBlur(a_ch, (0, 0), chroma_sigma)
        b_ch = cv2.GaussianBlur(b_ch, (0, 0), chroma_sigma)
    out = cv2.cvtColor(cv2.merge([luma_out, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    return encode(out, quality)


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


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

    wall_l = []
    wall_a = []
    wall_b = []
    woods = []
    grads = []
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
    wall_mean = float(np.mean([w.mean() for w in wall_stack]))
    wood_mean = float(np.mean([w.mean() for w in woods]))
    size = statistics.fmean(len(o) for o in outs)

    print(
        f"{label:40s} mean={statistics.fmean(s):5.2f} p95={s[int(0.95 * (N - 1))]:5.2f} ms "
        f"bytes={size:6.0f} | wall_t={wall_t:4.2f} wall_s={wall_s:4.2f} wall_ct={wall_ct:4.2f} "
        f"wood_lap={wood_lap:6.1f} wood_mean={wood_mean:5.1f} maxgrad={maxgrad:4.0f}",
        flush=True,
    )

    if render:
        for idx in render_frames:
            (OUT_DIR / f"{label}__f{idx:03d}.jpg").write_bytes(outs[idx])
    return {
        "label": label,
        "mean": statistics.fmean(s),
        "p95": s[int(0.95 * (N - 1))],
        "bytes": size,
        "wall_t": wall_t,
        "wall_s": wall_s,
        "wall_ct": wall_ct,
        "wood_lap": wood_lap,
        "maxgrad": maxgrad,
        "wall_mean": wall_mean,
        "wood_mean": wood_mean,
    }


def raw_baseline():
    wall_l = []
    wall_a = []
    wall_b = []
    woods = []
    grads = []
    for data in RAW:
        bgr = decode(data)
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        wall_l.append(gray[WALL].astype(np.float32))
        woods.append(gray[WOOD].astype(np.float32))
        grads.append(float(np.abs(np.diff(gray[PIPE].astype(np.float32), axis=1)).max()))
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        wall_a.append(lab[WALL][:, :, 1].astype(np.float32))
        wall_b.append(lab[WALL][:, :, 2].astype(np.float32))
    wall_stack = np.stack(wall_l)
    print(
        f"{'RAW (untouched)':40s} bytes={statistics.fmean(len(d) for d in RAW):6.0f} | "
        f"wall_t={wall_stack.std(axis=0).mean():4.2f} "
        f"wall_s={np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in wall_stack]):4.2f} "
        f"wall_ct={max(np.stack(wall_a).std(axis=0).mean(), np.stack(wall_b).std(axis=0).mean()):4.2f} "
        f"wood_lap={np.mean([cv2.Laplacian(w, cv2.CV_32F).var() for w in woods]):6.1f} "
        f"wood_mean={np.mean([w.mean() for w in woods]):5.1f} "
        f"maxgrad={np.mean(grads):4.0f}",
        flush=True,
    )


def build_candidates():
    c = {}
    # Reference: old defaults.
    c["REF_old_defaults"] = lambda d: simple_chain(
        d,
        d=5,
        sc=25,
        ss=5,
        clahe_clip=2.0,
        usm_r=1.0,
        usm_a=0.55,
        usm_t=2,
        chroma_sigma=0.0,
        quality=82,
    )
    # Simple tuned chains.
    c["S_bilat7_sc18_clahe0.5"] = lambda d: simple_chain(
        d,
        d=7,
        sc=18,
        ss=5,
        clahe_clip=0.5,
        usm_r=1.0,
        usm_a=0.30,
        usm_t=8,
    )
    c["S_bilat7_sc22_clahe0.8"] = lambda d: simple_chain(
        d,
        d=7,
        sc=22,
        ss=5,
        clahe_clip=0.8,
        usm_r=1.0,
        usm_a=0.30,
        usm_t=8,
    )
    c["S_bilat7_sc22_clahe0"] = lambda d: simple_chain(
        d,
        d=7,
        sc=22,
        ss=5,
        clahe_clip=0.0,
        usm_r=1.0,
        usm_a=0.35,
        usm_t=8,
    )

    # Base/detail split chains.
    c["G15_core10_25_g1_clahe2_m70_usm25"] = lambda d: split_chain(
        d,
        base_filter="gauss",
        gauss_sigma=1.5,
        core_lo=1.0,
        core_hi=2.5,
        detail_gain=1.0,
        clahe_clip=2.0,
        clahe_mix=0.7,
        usm_a=0.25,
        usm_t=8,
    )
    c["G15_core12_28_g1_clahe2_m60_usm20"] = lambda d: split_chain(
        d,
        base_filter="gauss",
        gauss_sigma=1.5,
        core_lo=1.2,
        core_hi=2.8,
        detail_gain=1.0,
        clahe_clip=2.0,
        clahe_mix=0.6,
        usm_a=0.20,
        usm_t=8,
    )
    c["G15_core10_25_g1.2_clahe2_m70_usm0"] = lambda d: split_chain(
        d,
        base_filter="gauss",
        gauss_sigma=1.5,
        core_lo=1.0,
        core_hi=2.5,
        detail_gain=1.2,
        clahe_clip=2.0,
        clahe_mix=0.7,
        usm_a=0.0,
        usm_t=0,
    )
    c["G15_core10_25_g1_clahe0_usm30"] = lambda d: split_chain(
        d,
        base_filter="gauss",
        gauss_sigma=1.5,
        core_lo=1.0,
        core_hi=2.5,
        detail_gain=1.0,
        clahe_clip=0.0,
        clahe_mix=0.0,
        usm_a=0.30,
        usm_t=8,
    )
    c["G15_core10_25_g1_clahe3_m60_usm25"] = lambda d: split_chain(
        d,
        base_filter="gauss",
        gauss_sigma=1.5,
        core_lo=1.0,
        core_hi=2.5,
        detail_gain=1.0,
        clahe_clip=3.0,
        clahe_mix=0.6,
        usm_a=0.25,
        usm_t=8,
    )
    c["G20_core12_30_g1.1_clahe2_m70_usm25"] = lambda d: split_chain(
        d,
        base_filter="gauss",
        gauss_sigma=2.0,
        core_lo=1.2,
        core_hi=3.0,
        detail_gain=1.1,
        clahe_clip=2.0,
        clahe_mix=0.7,
        usm_a=0.25,
        usm_t=8,
    )
    c["B7_core10_25_g1_clahe2_m70_usm25"] = lambda d: split_chain(
        d,
        base_filter="bilat",
        d=7,
        sc=25,
        ss=7,
        core_lo=1.0,
        core_hi=2.5,
        detail_gain=1.0,
        clahe_clip=2.0,
        clahe_mix=0.7,
        usm_a=0.25,
        usm_t=8,
    )
    c["B7_core12_30_g1_clahe2_m80_usm25"] = lambda d: split_chain(
        d,
        base_filter="bilat",
        d=7,
        sc=30,
        ss=7,
        core_lo=1.2,
        core_hi=3.0,
        detail_gain=1.0,
        clahe_clip=2.0,
        clahe_mix=0.8,
        usm_a=0.25,
        usm_t=8,
    )
    c["B5_core10_25_g1_clahe1.5_m70_usm30"] = lambda d: split_chain(
        d,
        base_filter="bilat",
        d=5,
        sc=20,
        ss=5,
        core_lo=1.0,
        core_hi=2.5,
        detail_gain=1.0,
        clahe_clip=1.5,
        clahe_mix=0.7,
        usm_a=0.30,
        usm_t=8,
    )
    c["G15_core12_28_g1.1_clahe2_m70_usm25_c2"] = lambda d: split_chain(
        d,
        base_filter="gauss",
        gauss_sigma=1.5,
        core_lo=1.2,
        core_hi=2.8,
        detail_gain=1.1,
        clahe_clip=2.0,
        clahe_mix=0.7,
        usm_a=0.25,
        usm_t=8,
        chroma_sigma=2.0,
    )
    return c


if __name__ == "__main__":
    raw_baseline()
    print("-" * 150, flush=True)
    results = []
    candidates = build_candidates()
    render_labels = {
        "S_bilat7_sc18_clahe0.5",
        "S_bilat7_sc22_clahe0.8",
        "G15_core10_25_g1_clahe2_m70_usm25",
        "G15_core12_28_g1_clahe2_m60_usm20",
        "G15_core10_25_g1.2_clahe2_m70_usm0",
        "G15_core10_25_g1_clahe0_usm30",
        "G15_core10_25_g1_clahe3_m60_usm25",
        "B7_core10_25_g1_clahe2_m70_usm25",
    }
    for label, fn in candidates.items():
        results.append(measure(label, fn, render=label in render_labels))
    print("-" * 150, flush=True)
    # Rank: want wall_t <= raw and wall_s <= raw, high wood_lap, moderate maxgrad.
    print("Sorted by wall_t then -wood_lap:")
    for r in sorted(results, key=lambda r: (r["wall_t"], -r["wood_lap"])):
        print(
            f"  {r['label']:42s} wall_t={r['wall_t']:.2f} wall_s={r['wall_s']:.2f} "
            f"wood_lap={r['wood_lap']:6.1f} maxgrad={r['maxgrad']:4.0f} "
            f"mean={r['mean']:.2f}ms bytes={r['bytes']:.0f}"
        )
