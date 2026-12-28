"""Search for better enhancement parameters using live frames.

Uses the 45 live frames captured from the E88 feed (every 3rd frame).
Measures temporal noise on the flat wall, spatial high-freq noise,
wood detail, edge strength, and processing time.

Goal: wall temporal noise < raw, wood_lap > raw, maxgrad not excessive.
"""

from __future__ import annotations

import time
import statistics
import cv2
import numpy as np
import simplejpeg
from pathlib import Path

FRAMES = sorted(Path("/tmp/kestrel_bench/live_raw").glob("frame_*.jpg"))[::3]
RAW = [f.read_bytes() for f in FRAMES]
N = len(RAW)

WALL = (slice(40, 330), slice(20, 140))  # flat wall region
WOOD = (slice(110, 350), slice(380, 620))  # wood/pipes region
PIPE = (slice(20, 200), slice(120, 300))  # edge/pipe region


def gray_of(bgr):
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)


def decode(data):
    return simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=True, fastupsample=True)


def usm(luma, radius, amount, threshold):
    blur = cv2.GaussianBlur(luma, (0, 0), radius)
    sharp = cv2.addWeighted(luma, 1.0 + amount, blur, -amount, 0)
    if threshold > 0:
        mask = cv2.absdiff(sharp, luma) >= threshold
        return np.where(mask, sharp, luma).astype(np.uint8)
    return sharp


def chain(data, d=5, sc=25, ss=5, clahe=2.0, usm_r=1.0, usm_a=0.55, usm_t=2, quality=82):
    """Enhancement chain with tunable parameters."""
    bgr = simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=True, fastupsample=True)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    L, A, B = cv2.split(lab)
    L = cv2.bilateralFilter(L, d, sc, ss)
    if clahe > 0:
        clah = cv2.createCLAHE(clipLimit=clahe, tileGridSize=(8, 8))
        L = clah.apply(L)
    L = usm(L, usm_r, usm_a, usm_t)
    out = cv2.cvtColor(cv2.merge([L, A, B]), cv2.COLOR_LAB2BGR)
    return simplejpeg.encode_jpeg(
        out, quality=quality, colorspace="BGR", colorsubsampling="420", fastdct=True
    )


def evaluate(label, **kw):
    """Run chain on all frames and return metrics."""
    # warmup
    for _ in range(3):
        chain(RAW[0], **kw)

    walls = []
    woods = []
    grad = []
    sizes = []
    times = []
    for data in RAW:
        t0 = time.perf_counter()
        out = chain(data, **kw)
        times.append((time.perf_counter() - t0) * 1000)
        sizes.append(len(out))

        g = gray_of(decode(out))
        walls.append(g[WALL])
        woods.append(g[WOOD])
        grad.append(np.abs(np.diff(g[PIPE].astype(np.float32), axis=1)).max())

    s = sorted(times)
    wall_stack = np.stack(walls).astype(np.float32)
    wall_t = float(wall_stack.std(axis=0).mean())
    wall_s = float(np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in wall_stack]))
    wood_lap = float(
        np.mean([cv2.Laplacian(w.astype(np.float32), cv2.CV_32F).var() for w in woods])
    )
    maxgrad = float(np.mean(grad))
    wall_mean = float(np.mean([w[WALL].mean() for w in walls]))
    wood_mean = float(np.mean([w[WOOD].mean() for w in walls]))

    print(
        f"{label:32s} "
        f"mean={statistics.fmean(s):5.2f} p95={s[int(0.95 * (N - 1))]:5.2f} ms "
        f"bytes={statistics.fmean(sizes):6.0f} | "
        f"wall_t={wall_t:5.2f} wall_s={wall_s:5.2f} wood_lap={wood_lap:6.1f} maxgrad={maxgrad:4.0f} "
        f"wall_mean={wall_mean:5.1f} wood_mean={wood_mean:5.1f}"
    )
    return {
        "label": label,
        "mean": statistics.fmean(s),
        "p95": s[int(0.95 * (N - 1))],
        "bytes": statistics.fmean(sizes),
        "wall_t": wall_t,
        "wall_s": wall_s,
        "wood_lap": wood_lap,
        "maxgrad": maxgrad,
    }


# baseline raw metrics
raw_gray = [gray_of(decode(d)) for d in RAW]
raw_wall = np.stack([g[WALL] for g in raw_gray]).astype(np.float32)
raw_wall_t = float(raw_wall.std(axis=0).mean())
raw_wall_s = float(np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in raw_wall]))
raw_woods = [g[WOOD] for g in raw_gray]
raw_wood_lap = float(
    np.mean([cv2.Laplacian(w.astype(np.float32), cv2.CV_32F).var() for w in raw_woods])
)
raw_grads = [np.abs(np.diff(g[PIPE].astype(np.float32), axis=1)).max() for g in raw_gray]
raw_maxgrad = float(np.mean(raw_grads))
raw_wall_mean = float(np.mean([w[WALL].mean() for w in raw_gray]))
raw_wood_mean = float(np.mean([w[WOOD].mean() for w in raw_gray]))
raw_bytes = statistics.fmean(len(d) for d in RAW)

print("=" * 110)
print(
    f"{'RAW baseline':32s} bytes={raw_bytes:6.0f} | wall_t={raw_wall_t:5.2f} wall_s={raw_wall_s:5.2f} wood_lap={raw_wood_lap:6.1f} maxgrad={raw_maxgrad:4.0f}"
)
print("=" * 110)

# current defaults (baseline)
evaluate(
    "current (d5 sc25 ss5, clahe2.0, usm0.55 r1.0 t2, q82)",
    d=5,
    sc=25,
    ss=5,
    clahe=2.0,
    usm_r=1.0,
    usm_a=0.55,
    usm_t=2,
    quality=82,
)

# experiment grid
results = []

# 1. bilateral sigmaColor variations
for sc in (15, 20, 25):
    results.append(
        evaluate(
            f"d5 sc{sc} ss5, clahe2.0, usm0.55 r1.0 t2",
            d=5,
            sc=sc,
            ss=5,
            clahe=2.0,
            usm_r=1.0,
            usm_a=0.55,
            usm_t=2,
        )
    )

# 2. CLAHE clip variations
for clahe in (1.5, 1.2, 1.0, 0.5, 0):
    results.append(
        evaluate(
            f"d5 sc25 ss5, clahe{clahe}, usm0.55 r1.0 t2",
            d=5,
            sc=25,
            ss=5,
            clahe=clahe,
            usm_r=1.0,
            usm_a=0.55,
            usm_t=2,
        )
    )

# 3. USM threshold variations
for t in (4, 6, 8, 10):
    results.append(
        evaluate(
            f"d5 sc25 ss5, clahe1.2, usm0.55 r1.0 t{t}",
            d=5,
            sc=25,
            ss=5,
            clahe=1.2,
            usm_r=1.0,
            usm_a=0.55,
            usm_t=t,
        )
    )

# 4. Bilateral diameter variations
for d in (7, 9):
    results.append(
        evaluate(
            f"d{d} sc30 ss7, clahe1.2, usm0.55 r1.0 t8",
            d=d,
            sc=30,
            ss=7,
            clahe=1.2,
            usm_r=1.0,
            usm_a=0.55,
            usm_t=8,
        )
    )

# 5. Bilateral + USM threshold combination
results.append(
    evaluate(
        "d5 sc25 ss5, clahe1.2, usm0.45 r1.0 t6",
        d=5,
        sc=25,
        ss=5,
        clahe=1.2,
        usm_r=1.0,
        usm_a=0.45,
        usm_t=6,
    )
)
results.append(
    evaluate(
        "d5 sc25 ss5, clahe1.2, usm0.40 r1.0 t8",
        d=5,
        sc=25,
        ss=5,
        clahe=1.2,
        usm_r=1.0,
        usm_a=0.40,
        usm_t=8,
    )
)
results.append(
    evaluate(
        "d5 sc25 ss5, clahe1.2, usm0.35 r1.0 t10",
        d=5,
        sc=25,
        ss=5,
        clahe=1.2,
        usm_r=1.0,
        usm_a=0.35,
        usm_t=10,
    )
)
results.append(
    evaluate(
        "d5 sc25 ss5, clahe1.2, usm0.30 r1.0 t12",
        d=5,
        sc=25,
        ss=5,
        clahe=1.2,
        usm_r=1.0,
        usm_a=0.30,
        usm_t=12,
    )
)

# 6. No CLAHE, stronger USM
results.append(
    evaluate(
        "d5 sc25 ss5, clahe0, usm0.45 r1.0 t8",
        d=5,
        sc=25,
        ss=5,
        clahe=0,
        usm_r=1.0,
        usm_a=0.45,
        usm_t=8,
    )
)
results.append(
    evaluate(
        "d5 sc25 ss5, clahe0, usm0.40 r1.0 t10",
        d=5,
        sc=25,
        ss=5,
        clahe=0,
        usm_r=1.0,
        usm_a=0.40,
        usm_t=10,
    )
)

# 7. No USM, only CLAHE
results.append(
    evaluate(
        "d5 sc25 ss5, clahe1.2, usm0", d=5, sc=25, ss=5, clahe=1.2, usm_r=1.0, usm_a=0, usm_t=0
    )
)


# 8. Chroma smoothing (only on a/b)
def chain_with_chroma(
    data, d=5, sc=25, ss=5, clahe=1.2, usm_r=1.0, usm_a=0.45, usm_t=8, chroma_sigma=1.5
):
    bgr = simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=True, fastupsample=True)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    L, A, B = cv2.split(lab)
    L = cv2.bilateralFilter(L, d, sc, ss)
    if clahe > 0:
        clah = cv2.createCLAHE(clipLimit=clahe, tileGridSize=(8, 8))
        L = clah.apply(L)
    L = usm(L, usm_r, usm_a, usm_t)
    A = cv2.GaussianBlur(A, (0, 0), chroma_sigma)
    B = cv2.GaussianBlur(B, (0, 0), chroma_sigma)
    out = cv2.cvtColor(cv2.merge([L, A, B]), cv2.COLOR_LAB2BGR)
    return simplejpeg.encode_jpeg(
        out, quality=82, colorspace="BGR", colorsubsampling="420", fastdct=True
    )


def evaluate_chroma(label, **kw):
    for _ in range(3):
        chain_with_chroma(RAW[0], **kw)
    walls = []
    woods = []
    grad = []
    sizes = []
    times = []
    for data in RAW:
        t0 = time.perf_counter()
        out = chain_with_chroma(data, **kw)
        times.append((time.perf_counter() - t0) * 1000)
        sizes.append(len(out))
        g = gray_of(decode(out))
        walls.append(g[WALL])
        woods.append(g[WOOD])
        grad.append(np.abs(np.diff(g[PIPE].astype(np.float32), axis=1)).max())
    s = sorted(times)
    wall_stack = np.stack(walls).astype(np.float32)
    wall_t = float(wall_stack.std(axis=0).mean())
    wall_s = float(np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in wall_stack]))
    wood_lap = float(
        np.mean([cv2.Laplacian(w.astype(np.float32), cv2.CV_32F).var() for w in woods])
    )
    maxgrad = float(np.mean(grad))
    print(
        f"{label:32s} "
        f"mean={statistics.fmean(s):5.2f} p95={s[int(0.95 * (N - 1))]:5.2f} ms "
        f"bytes={statistics.fmean(sizes):6.0f} | "
        f"wall_t={wall_t:5.2f} wall_s={wall_s:5.2f} wood_lap={wood_lap:6.1f} maxgrad={maxgrad:4.0f}"
    )
    return {
        "label": label,
        "mean": statistics.fmean(s),
        "p95": s[int(0.95 * (N - 1))],
        "bytes": statistics.fmean(sizes),
        "wall_t": wall_t,
        "wall_s": wall_s,
        "wood_lap": wood_lap,
        "maxgrad": maxgrad,
    }


results.append(
    evaluate_chroma("d5 sc25 ss5, clahe1.2, usm0.45 r1.0 t8, chroma1.5", chroma_sigma=1.5)
)
results.append(
    evaluate_chroma("d5 sc25 ss5, clahe1.2, usm0.40 r1.0 t8, chroma1.5", chroma_sigma=1.5)
)
results.append(
    evaluate_chroma("d5 sc25 ss5, clahe1.2, usm0.35 r1.0 t10, chroma1.5", chroma_sigma=1.5)
)

# 9. Higher quality JPEG (q88) with lighter processing
results.append(
    evaluate(
        "d5 sc25 ss5, clahe1.2, usm0.40 r1.0 t8, q88",
        d=5,
        sc=25,
        ss=5,
        clahe=1.2,
        usm_r=1.0,
        usm_a=0.40,
        usm_t=8,
        quality=88,
    )
)


# 10. Edge-preserving filter (slow but worth testing)
def chain_epf(data, sigma_s=30, sigma_r=0.2):
    bgr = simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=True, fastupsample=True)
    bgr = cv2.edgePreservingFilter(bgr, cv2.RECURS_FILTER, sigma_s, sigma_r)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    L, A, B = cv2.split(lab)
    if clahe > 0:
        clah = cv2.createCLAHE(clipLimit=1.2, tileGridSize=(8, 8))
        L = clah.apply(L)
    L = usm(L, 1.0, 0.40, 8)
    A = cv2.GaussianBlur(A, (0, 0), 1.5)
    B = cv2.GaussianBlur(B, (0, 0), 1.5)
    out = cv2.cvtColor(cv2.merge([L, A, B]), cv2.COLOR_LAB2BGR)
    return simplejpeg.encode_jpeg(
        out, quality=85, colorspace="BGR", colorsubsampling="420", fastdct=True
    )


# patch clahe variable
clahe = 1.2


def evaluate_epf(label, **kw):
    for _ in range(3):
        chain_epf(RAW[0], **kw)
    walls = []
    woods = []
    grad = []
    sizes = []
    times = []
    for data in RAW:
        t0 = time.perf_counter()
        out = chain_epf(data, **kw)
        times.append((time.perf_counter() - t0) * 1000)
        sizes.append(len(out))
        g = gray_of(decode(out))
        walls.append(g[WALL])
        woods.append(g[WOOD])
        grad.append(np.abs(np.diff(g[PIPE].astype(np.float32), axis=1)).max())
    s = sorted(times)
    wall_stack = np.stack(walls).astype(np.float32)
    wall_t = float(wall_stack.std(axis=0).mean())
    wall_s = float(np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in wall_stack]))
    wood_lap = float(
        np.mean([cv2.Laplacian(w.astype(np.float32), cv2.CV_32F).var() for w in woods])
    )
    maxgrad = float(np.mean(grad))
    print(
        f"{label:32s} "
        f"mean={statistics.fmean(s):5.2f} p95={s[int(0.95 * (N - 1))]:5.2f} ms "
        f"bytes={statistics.fmean(sizes):6.0f} | "
        f"wall_t={wall_t:5.2f} wall_s={wall_s:5.2f} wood_lap={wood_lap:6.1f} maxgrad={maxgrad:4.0f}"
    )
    return {
        "label": label,
        "mean": statistics.fmean(s),
        "p95": s[int(0.95 * (N - 1))],
        "bytes": statistics.fmean(sizes),
        "wall_t": wall_t,
        "wall_s": wall_s,
        "wood_lap": wood_lap,
        "maxgrad": maxgrad,
    }


results.append(evaluate_epf("epf_recurs s30 r0.2, clahe1.2, usm0.40 t8, chroma1.5"))
results.append(evaluate_epf("epf_recurs s50 r0.3, clahe1.2, usm0.35 t8, chroma1.5"))

print("=" * 110)
print("Best candidates (wall_t < raw, wood_lap > raw, maxgrad reasonable):")
best = []
for r in results:
    if (
        r["wall_t"] < raw_wall_t
        and r["wood_lap"] > raw_wood_lap
        and r["maxgrad"] < raw_maxgrad + 20
    ):
        best.append(r)
best.sort(key=lambda x: (x["wall_t"], -x["wood_lap"], x["maxgrad"]))
for b in best[:5]:
    print(f"  {b['label']}")
