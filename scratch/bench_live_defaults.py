"""Historical Gaussian-coring round benchmark (superseded by bench_live_clean.py).

Runs the real ``FrameEnhancer`` / ``EnhancementSettings`` from kestrel_e88 on
45 live E88 frames (every 3rd of 133 captured concurrently from /mjpeg and
/mjpeg/enhanced), plus component microbenchmarks and the old-defaults replica
for comparison. Kept for reference; the NLM + temporal chain is benchmarked by
``bench_live_clean.py`` on ``/tmp/kestrel_bench/live_now``.

Outputs:
  /tmp/kestrel_bench/final/<label>__fNNN.jpg
Run from the repo root: .venv/bin/python scratch/bench_live_defaults.py
"""

from __future__ import annotations

import shutil
import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

from kestrel_e88.config import EnhancementSettings
from kestrel_e88.services.enhance import FrameEnhancer

ROOT = Path("/tmp/kestrel_bench")
RAW_DIR = ROOT / "live_raw"
ALL_FILES = sorted(RAW_DIR.glob("frame_*.jpg"))
SAMPLE_INDEXES = list(range(0, len(ALL_FILES), 3))
FILES = [ALL_FILES[i] for i in SAMPLE_INDEXES]
RAW = [f.read_bytes() for f in FILES]
N = len(RAW)

OUT = ROOT / "final"
OUT.mkdir(exist_ok=True)

WALL = (slice(40, 330), slice(20, 140))
WOOD = (slice(110, 350), slice(380, 620))
PIPE = (slice(20, 200), slice(120, 300))
RENDER_IDX = (0, 15, 30)


def decode(data: bytes) -> np.ndarray:
    return simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=False, fastupsample=True)


def gray_of(bgr: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)


def raw_metrics() -> dict[str, float]:
    wall_l, wall_a, wall_b, woods, grads, wall_means, wood_means = [], [], [], [], [], [], []
    for data in RAW:
        bgr = decode(data)
        g = gray_of(bgr).astype(np.float32)
        wall_l.append(g[WALL])
        woods.append(g[WOOD])
        grads.append(float(np.abs(np.diff(g[PIPE], axis=1)).max()))
        wall_means.append(float(g[WALL].mean()))
        wood_means.append(float(g[WOOD].mean()))
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        wall_a.append(lab[WALL][:, :, 1].astype(np.float32))
        wall_b.append(lab[WALL][:, :, 2].astype(np.float32))
    ws = np.stack(wall_l)
    return dict(
        mean_ms=0.0,
        p95_ms=0.0,
        bytes=statistics.fmean(len(d) for d in RAW),
        wall_t=float(ws.std(axis=0).mean()),
        wall_s=float(np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in ws])),
        wall_ct=float(
            max(np.stack(wall_a).std(axis=0).mean(), np.stack(wall_b).std(axis=0).mean())
        ),
        wood_lap=float(np.mean([cv2.Laplacian(w, cv2.CV_32F).var() for w in woods])),
        maxgrad=float(np.mean(grads)),
        wall_mean=statistics.fmean(wall_means),
        wood_mean=statistics.fmean(wood_means),
    )


def measure(label: str, fn, raw_label: str | None = None) -> dict[str, float]:
    for i in range(3):
        fn(RAW[i])
    times, outs = [], []
    for data in RAW:
        t0 = time.perf_counter()
        o = fn(data)
        times.append((time.perf_counter() - t0) * 1000.0)
        outs.append(o)
    s = sorted(times)
    wall_l, wall_a, wall_b, woods, grads, wall_means, wood_means = [], [], [], [], [], [], []
    for o in outs:
        bgr = decode(o)
        g = gray_of(bgr).astype(np.float32)
        wall_l.append(g[WALL])
        woods.append(g[WOOD])
        grads.append(float(np.abs(np.diff(g[PIPE], axis=1)).max()))
        wall_means.append(float(g[WALL].mean()))
        wood_means.append(float(g[WOOD].mean()))
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        wall_a.append(lab[WALL][:, :, 1].astype(np.float32))
        wall_b.append(lab[WALL][:, :, 2].astype(np.float32))
    ws = np.stack(wall_l)
    m = dict(
        mean_ms=statistics.fmean(s),
        p95_ms=s[int(0.95 * (N - 1))],
        bytes=statistics.fmean(len(o) for o in outs),
        wall_t=float(ws.std(axis=0).mean()),
        wall_s=float(np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in ws])),
        wall_ct=float(
            max(np.stack(wall_a).std(axis=0).mean(), np.stack(wall_b).std(axis=0).mean())
        ),
        wood_lap=float(np.mean([cv2.Laplacian(w, cv2.CV_32F).var() for w in woods])),
        maxgrad=float(np.mean(grads)),
        wall_mean=statistics.fmean(wall_means),
        wood_mean=statistics.fmean(wood_means),
    )
    print(
        f"{label:26s} mean={m['mean_ms']:5.2f} p95={m['p95_ms']:5.2f} ms bytes={m['bytes']:6.0f} | "
        f"wall_t={m['wall_t']:5.2f} wall_s={m['wall_s']:5.2f} wall_ct={m['wall_ct']:5.2f} "
        f"wood_lap={m['wood_lap']:6.1f} maxgrad={m['maxgrad']:5.0f} "
        f"wall_mean={m['wall_mean']:5.1f} wood_mean={m['wood_mean']:5.1f}",
        flush=True,
    )
    for idx in RENDER_IDX:
        slot = SAMPLE_INDEXES[idx]
        if label == "raw_live":
            shutil.copyfile(ALL_FILES[slot], OUT / f"{label}__f{idx:03d}.jpg")
        else:
            (OUT / f"{label}__f{idx:03d}.jpg").write_bytes(outs[idx])
    return m


def old_defaults(data: bytes) -> bytes:
    """Exact replica of the first (grainy) enhancement defaults."""
    bgr = simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=True, fastupsample=True)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    luma, a_ch, b_ch = cv2.split(lab)
    luma = cv2.bilateralFilter(luma, 5, 25, 5)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    luma = clahe.apply(luma)
    blur = cv2.GaussianBlur(luma, (0, 0), 1.0)
    sharp = cv2.addWeighted(luma, 1.55, blur, -0.55, 0)
    mask = cv2.absdiff(sharp, luma) >= 2
    luma = np.where(mask, sharp, luma).astype(np.uint8)
    out = cv2.cvtColor(cv2.merge([luma, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    return simplejpeg.encode_jpeg(
        out, quality=82, colorspace="BGR", colorsubsampling="420", fastdct=True
    )


def microbenchmarks() -> None:
    data = RAW[15]
    bgr = decode(data)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    luma, a_ch, b_ch = cv2.split(lab)
    base = cv2.GaussianBlur(luma, (0, 0), 1.6)
    clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8))
    out_bgr = bgr.copy()

    def bench(label: str, fn, n: int = 60) -> None:
        for _ in range(8):
            fn()
        ts = []
        for _ in range(n):
            t0 = time.perf_counter()
            fn()
            ts.append((time.perf_counter() - t0) * 1000.0)
        s = sorted(ts)
        print(f"  {label:46s} mean={statistics.fmean(s):6.2f} p95={s[int(0.95 * (n - 1))]:6.2f} ms")

    print("\nComponent microbenchmarks (single 640x480 frame, 60 runs):", flush=True)
    bench(
        "simplejpeg decode accurate",
        lambda: simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=False, fastupsample=True),
    )
    bench(
        "simplejpeg decode fastdct",
        lambda: simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=True, fastupsample=True),
    )
    bench("BGR->LAB + split", lambda: cv2.split(cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)))
    bench("GaussianBlur L sigma 1.6 (base split)", lambda: cv2.GaussianBlur(luma, (0, 0), 1.6))
    bench("bilateralFilter L d7 sc25 ss7", lambda: cv2.bilateralFilter(luma, 7, 25, 7))
    bench("CLAHE L 8x8 clip 1.5", lambda: clahe.apply(luma))
    bench(
        "chroma Gaussian a/b sigma 2.0",
        lambda: (cv2.GaussianBlur(a_ch, (0, 0), 2.0), cv2.GaussianBlur(b_ch, (0, 0), 2.0)),
    )
    bench("fastNlMeansDenoising L h3 7x7", lambda: cv2.fastNlMeansDenoising(luma, None, 3, 7, 7))
    bench(
        "edgePreservingFilter RECURS s30 r0.2",
        lambda: cv2.edgePreservingFilter(bgr, cv2.RECURS_FILTER, 30, 0.2),
    )
    bench(
        "LAB->BGR + merge", lambda: cv2.cvtColor(cv2.merge([luma, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    )
    bench(
        "simplejpeg encode q85 420 accurate",
        lambda: simplejpeg.encode_jpeg(
            out_bgr, quality=85, colorspace="BGR", colorsubsampling="420", fastdct=False
        ),
    )
    bench(
        "simplejpeg encode q85 420 fastdct",
        lambda: simplejpeg.encode_jpeg(
            out_bgr, quality=85, colorspace="BGR", colorsubsampling="420", fastdct=True
        ),
    )
    bench(
        "simplejpeg encode q82 420 fastdct",
        lambda: simplejpeg.encode_jpeg(
            out_bgr, quality=82, colorspace="BGR", colorsubsampling="420", fastdct=True
        ),
    )
    print("  encode sizes (frame 15 enhanced source):")
    for q in (82, 85, 88):
        for sub in ("420", "444"):
            for fast in (False, True):
                size = len(
                    simplejpeg.encode_jpeg(
                        out_bgr, quality=q, colorspace="BGR", colorsubsampling=sub, fastdct=fast
                    )
                )
                print(f"    q{q} {sub} fastdct={fast}: {size} B")


if __name__ == "__main__":
    print(f"Live raw frames: {len(ALL_FILES)} captured; using every 3rd = {N} frames", flush=True)
    raw = raw_metrics()
    print(
        f"{'raw_live':26s} bytes={raw['bytes']:6.0f} | wall_t={raw['wall_t']:5.2f} wall_s={raw['wall_s']:5.2f} "
        f"wall_ct={raw['wall_ct']:5.2f} wood_lap={raw['wood_lap']:6.1f} maxgrad={raw['maxgrad']:5.0f} "
        f"wall_mean={raw['wall_mean']:5.1f} wood_mean={raw['wood_mean']:5.1f}"
    )
    for idx in RENDER_IDX:
        shutil.copyfile(ALL_FILES[SAMPLE_INDEXES[idx]], OUT / f"raw_live__f{idx:03d}.jpg")
    print("-" * 150, flush=True)

    default_enhancer = FrameEnhancer()
    variants: list[tuple[str, object]] = [
        ("default", lambda d: default_enhancer.enhance_jpeg(d)),
        ("old_defaults", old_defaults),
        ("clahe_1.5", lambda d: FrameEnhancer(EnhancementSettings(clahe_clip=1.5)).enhance_jpeg(d)),
        ("clahe_0.5", lambda d: FrameEnhancer(EnhancementSettings(clahe_clip=0.5)).enhance_jpeg(d)),
        (
            "bilateral_base",
            lambda d: FrameEnhancer(EnhancementSettings(denoise="bilateral")).enhance_jpeg(d),
        ),
        (
            "no_denoise",
            lambda d: FrameEnhancer(EnhancementSettings(denoise="none")).enhance_jpeg(d),
        ),
        ("edge_0.3", lambda d: FrameEnhancer(EnhancementSettings(edge_amount=0.3)).enhance_jpeg(d)),
        ("upscale_1.5", lambda d: FrameEnhancer(EnhancementSettings(scale=1.5)).enhance_jpeg(d)),
        (
            "chroma_off",
            lambda d: FrameEnhancer(EnhancementSettings(chroma_sigma=0.0)).enhance_jpeg(d),
        ),
        (
            "contrast_1.0",
            lambda d: FrameEnhancer(EnhancementSettings(contrast_gain=1.0)).enhance_jpeg(d),
        ),
        ("usm_0.35", lambda d: FrameEnhancer(EnhancementSettings(usm_amount=0.35)).enhance_jpeg(d)),
        ("usm_0.10", lambda d: FrameEnhancer(EnhancementSettings(usm_amount=0.10)).enhance_jpeg(d)),
    ]
    for label, fn in variants:
        measure(label, fn)  # type: ignore[arg-type]
    microbenchmarks()
