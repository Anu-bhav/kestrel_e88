"""Multi-frame benchmark of the NLM + temporal display-stream defaults.

Runs the production ``FrameEnhancer`` / ``EnhancementSettings`` sequentially
over all 90 consecutive real E88 frames in /tmp/kestrel_bench/live_now
(21.9 fps, current scene with lights on), plus ablations and the previous
Gaussian-coring defaults (kept in the code as ``denoise="gaussian"``).

Outputs:
  /tmp/kestrel_bench/clean/<label>__fNNN.jpg
  /tmp/kestrel_bench/clean/bench.out (redirect stdout to save)
Run from the repo root: .venv/bin/python scratch/bench_live_clean.py
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

from kestrel_e88.config import EnhancementSettings
from kestrel_e88.services.enhance import FrameEnhancer

ROOT = Path("/tmp/kestrel_bench")
RAW_DIR = ROOT / "live_now"
ALL_FILES = sorted(RAW_DIR.glob("frame_*.jpg"))
RAW = [f.read_bytes() for f in ALL_FILES]
N = len(RAW)
OUT = ROOT / "clean"
OUT.mkdir(exist_ok=True)
RENDER_IDX = (0, 45, 89)
SHEET_IDX = 45

WALL = (slice(40, 320), slice(15, 200))
WOOD = (slice(90, 360), slice(450, 620))
EDGE = (slice(20, 360), slice(230, 430))


def decode(data: bytes) -> np.ndarray:
    return simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=False, fastupsample=True)


def _metrics(outs: list[bytes]) -> dict[str, float]:
    raw_gray = [cv2.cvtColor(decode(d), cv2.COLOR_BGR2GRAY).astype(np.float32) for d in RAW]
    wall_l, wall_a, wall_b, woods, grads, wood_dy, edge_corr = [], [], [], [], [], [], []
    for raw_g, o in zip(raw_gray, outs):
        bgr = decode(o)
        g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
        wall_l.append(g[WALL])
        woods.append(g[WOOD])
        grads.append(float(np.abs(np.diff(g[EDGE], axis=1)).max()))
        wood_dy.append(float(np.abs(np.diff(g[WOOD], axis=0)).mean()))
        gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
        mag = np.sqrt(gx * gx + gy * gy)[WOOD].ravel()
        rx = cv2.Sobel(raw_g, cv2.CV_32F, 1, 0, ksize=3)
        ry = cv2.Sobel(raw_g, cv2.CV_32F, 0, 1, ksize=3)
        rmag = np.sqrt(rx * rx + ry * ry)[WOOD].ravel()
        edge_corr.append(float(np.corrcoef(mag, rmag)[0, 1]))
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        wall_a.append(lab[WALL][:, :, 1].astype(np.float32))
        wall_b.append(lab[WALL][:, :, 2].astype(np.float32))
    ws = np.stack(wall_l)
    return dict(
        bytes=statistics.fmean(len(o) for o in outs),
        wall_t=float(ws.std(axis=0).mean()),
        wall_s=float(np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in ws])),
        wall_ct=float(max(np.stack(wall_a).std(axis=0).mean(), np.stack(wall_b).std(axis=0).mean())),
        wood_lap=float(np.mean([cv2.Laplacian(w, cv2.CV_32F).var() for w in woods])),
        maxgrad=float(np.mean(grads)),
        wood_dy=float(statistics.fmean(wood_dy)),
        edge_corr=float(statistics.fmean(edge_corr)),
    )


def _print_row(label: str, m: dict[str, float], times: list[float] | None) -> None:
    timing = ""
    if times:
        s = sorted(times)
        timing = f"mean={statistics.fmean(s):5.2f} p95={s[int(0.95 * (N - 1))]:5.2f} ms "
    print(
        f"{label:26s} {timing}bytes={m['bytes']:6.0f} | wall_t={m['wall_t']:5.2f} wall_s={m['wall_s']:5.2f} "
        f"wall_ct={m['wall_ct']:5.2f} wood_lap={m['wood_lap']:6.1f} maxgrad={m['maxgrad']:5.0f} "
        f"wood_dy={m['wood_dy']:5.2f} edge_corr={m['edge_corr']:.3f}",
        flush=True,
    )


def run_variant(label: str, settings_fn, renders: bool = False) -> list[bytes]:
    enhancer = settings_fn()
    times, outs = [], []
    for data in RAW:
        t0 = time.perf_counter()
        o = enhancer.enhance_jpeg(data)
        times.append((time.perf_counter() - t0) * 1000.0)
        outs.append(o)
    m = _metrics(outs)
    _print_row(label, m, times)
    if renders:
        for idx in RENDER_IDX:
            (OUT / f"{label}__f{idx:03d}.jpg").write_bytes(outs[idx])
    return outs


def microbenchmarks() -> None:
    data = RAW[45]
    bgr = decode(data)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    luma = lab[:, :, 0]
    a_ch, b_ch = lab[:, :, 1], lab[:, :, 2]

    def bench(label: str, fn, n: int = 40) -> None:
        for _ in range(6):
            fn()
        ts = []
        for _ in range(n):
            t0 = time.perf_counter()
            fn()
            ts.append((time.perf_counter() - t0) * 1000.0)
        s = sorted(ts)
        print(f"  {label:44s} mean={statistics.fmean(s):6.2f} p95={s[int(0.95 * (n - 1))]:6.2f} ms")

    print("\nComponent microbenchmarks (single 640x480 frame, 40 runs):", flush=True)
    bench("simplejpeg decode accurate", lambda: decode(data))
    bench("BGR->LAB + split", lambda: cv2.split(cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)))
    bench("fastNlMeansDenoising L h3 7x7", lambda: cv2.fastNlMeansDenoising(luma, None, 3, 7, 7))
    bench(
        "fastNlMeansDenoising L h3 7x21",
        lambda: cv2.fastNlMeansDenoising(luma, None, 3, 7, 21),
    )
    bench("GaussianBlur L sigma 1.4", lambda: cv2.GaussianBlur(luma, (0, 0), 1.4))
    bench(
        "chroma Gaussian a/b sigma 4.0",
        lambda: (cv2.GaussianBlur(a_ch, (0, 0), 4.0), cv2.GaussianBlur(b_ch, (0, 0), 4.0)),
    )
    bench("LAB->BGR + merge", lambda: cv2.cvtColor(cv2.merge([luma, a_ch, b_ch]), cv2.COLOR_LAB2BGR))
    out_bgr = cv2.cvtColor(cv2.merge([luma, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    bench(
        "simplejpeg encode q88 420 accurate",
        lambda: simplejpeg.encode_jpeg(out_bgr, quality=88, colorspace="BGR", colorsubsampling="420", fastdct=False),
    )
    print("  encode sizes (denoised frame 45):", flush=True)
    enh = FrameEnhancer()
    enh.enhance_jpeg(RAW[45])
    # re-encode the decoded enhanced frame at several settings for size context
    enhanced_bgr = decode(enh.enhance_jpeg(RAW[45]))
    for q in (82, 85, 88, 90):
        for sub in ("420", "444"):
            size = len(
                simplejpeg.encode_jpeg(
                    enhanced_bgr, quality=q, colorspace="BGR", colorsubsampling=sub, fastdct=False
                )
            )
            print(f"    q{q} {sub}: {size} B")


if __name__ == "__main__":
    print(f"Live raw frames: {len(ALL_FILES)} consecutive ({N} used, 21.9 fps)", flush=True)
    raw_m = _metrics(RAW)
    _print_row("raw_live", raw_m, None)
    for idx in RENDER_IDX:
        (OUT / f"raw_live__f{idx:03d}.jpg").write_bytes(RAW[idx])
    print("-" * 170, flush=True)

    variants: list[tuple[str, object, bool]] = [
        ("new_default", lambda: FrameEnhancer(), True),
        (
            "old_gaussian_defaults",
            lambda: FrameEnhancer(
                EnhancementSettings(
                    quality=85,
                    denoise="gaussian",
                    usm_radius=1.6,
                    usm_amount=0.20,
                    usm_threshold=2,
                    chroma_sigma=2.0,
                    contrast_gain=1.04,
                )
            ),
            True,
        ),
        ("spatial_nlm_only", lambda: FrameEnhancer(EnhancementSettings(temporal_alpha=0.0)), True),
        ("nlm_h2", lambda: FrameEnhancer(EnhancementSettings(nlmeans_h=2.0)), True),
        ("nlm_h4", lambda: FrameEnhancer(EnhancementSettings(nlmeans_h=4.0)), False),
        ("nlm_h8", lambda: FrameEnhancer(EnhancementSettings(nlmeans_h=8.0)), False),
        ("nlm_h10", lambda: FrameEnhancer(EnhancementSettings(nlmeans_h=10.0)), True),
        ("no_edge_sharpen", lambda: FrameEnhancer(EnhancementSettings(usm_amount=0.0)), True),
        (
            "clahe_1.5",
            lambda: FrameEnhancer(EnhancementSettings(clahe_clip=1.5)),
            True,
        ),
        (
            "chroma_off",
            lambda: FrameEnhancer(EnhancementSettings(chroma_sigma=0.0)),
            True,
        ),
        (
            "upscale_1.5",
            lambda: FrameEnhancer(EnhancementSettings(scale=1.5)),
            True,
        ),
        ("quality_85", lambda: FrameEnhancer(EnhancementSettings(quality=85)), False),
        ("quality_90", lambda: FrameEnhancer(EnhancementSettings(quality=90)), False),
    ]
    for label, fn, renders in variants:
        run_variant(label, fn, renders)  # type: ignore[arg-type]
    microbenchmarks()
