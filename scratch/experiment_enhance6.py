"""Compare Gaussian vs bilateral base for the coring chain (no CLAHE)."""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

from experiment_enhance import N, PIPE, RAW, WALL, WOOD, usm_float

OUT_DIR = Path("/tmp/kestrel_bench/exp8")
OUT_DIR.mkdir(exist_ok=True)


def decode(data: bytes) -> np.ndarray:
    return simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=False, fastupsample=True)


def encode(bgr: np.ndarray, quality: int = 85) -> bytes:
    return simplejpeg.encode_jpeg(
        bgr, quality=quality, colorspace="BGR", colorsubsampling="420", fastdct=False
    )


def chain(
    data: bytes,
    base_mode: str = "gaussian",
    sigma: float = 1.6,
    usm_a: float = 0.20,
    gg: float = 1.04,
    chroma: float = 2.0,
) -> bytes:
    bgr = decode(data)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    luma_u8, a_ch, b_ch = cv2.split(lab)
    if base_mode == "gaussian":
        base = cv2.GaussianBlur(luma_u8, (0, 0), sigma)
    elif base_mode == "bilateral":
        base = cv2.bilateralFilter(luma_u8, 5, 20, 5)
    elif base_mode == "bilateral7":
        base = cv2.bilateralFilter(luma_u8, 7, 25, 7)
    else:
        raise ValueError(base_mode)
    base_f = base.astype(np.float32)
    detail = luma_u8.astype(np.float32) - base_f
    gate = np.clip((np.abs(detail) - 1.0) / 2.0, 0.0, 1.0)
    detail = detail * gate * (1.0 + usm_a)
    luma_f = base_f + detail
    luma_f = 128.0 + (luma_f - 128.0) * gg
    luma_f = usm_float(luma_f, 1.0, 0.20, 8.0)
    luma_out = np.clip(luma_f, 0, 255).astype(np.uint8)
    a_ch = cv2.GaussianBlur(a_ch, (0, 0), chroma)
    b_ch = cv2.GaussianBlur(b_ch, (0, 0), chroma)
    out = cv2.cvtColor(cv2.merge([luma_out, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    return encode(out)


def measure(label, fn, render=False):
    for _ in range(3):
        fn(RAW[0])
    times, outs = [], []
    for d in RAW:
        t0 = time.perf_counter()
        o = fn(d)
        times.append((time.perf_counter() - t0) * 1000)
        outs.append(o)
    s = sorted(times)
    wall_l, wall_a, wall_b, woods, grads = [], [], [], [], []
    for o in outs:
        bgr = decode(o)
        g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        wall_l.append(g[WALL].astype(np.float32))
        woods.append(g[WOOD].astype(np.float32))
        grads.append(float(np.abs(np.diff(g[PIPE].astype(np.float32), axis=1)).max()))
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        wall_a.append(lab[WALL][:, :, 1].astype(np.float32))
        wall_b.append(lab[WALL][:, :, 2].astype(np.float32))
    ws = np.stack(wall_l)
    print(
        f"{label:32s} mean={statistics.fmean(s):5.2f} p95={s[int(0.95 * (N - 1))]:5.2f} ms "
        f"bytes={statistics.fmean(len(o) for o in outs):6.0f} | "
        f"wall_t={ws.std(axis=0).mean():4.2f} wall_s={np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in ws]):4.2f} "
        f"wall_ct={max(np.stack(wall_a).std(axis=0).mean(), np.stack(wall_b).std(axis=0).mean()):4.2f} "
        f"wood_lap={np.mean([cv2.Laplacian(w, cv2.CV_32F).var() for w in woods]):6.1f} "
        f"maxgrad={np.mean(grads):4.0f}",
        flush=True,
    )
    if render:
        for idx in (0, 15, 30):
            (OUT_DIR / f"{label}__f{idx:03d}.jpg").write_bytes(outs[idx])


if __name__ == "__main__":
    print("RAW: wall_t=1.15 wall_s=1.75 wall_ct=1.43 wood_lap=54.3 maxgrad=47 bytes=22938")
    measure("G_s16_a20_gg104_u20t8", lambda d: chain(d, "gaussian"), render=True)
    measure("B5_a20_gg104_u20t8", lambda d: chain(d, "bilateral"), render=True)
    measure("B7_a20_gg104_u20t8", lambda d: chain(d, "bilateral7"), render=True)
