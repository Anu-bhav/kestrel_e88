"""Benchmark the production FrameEnhancer on real E88 frames.

Usage (from repo root):  .venv/bin/python scratch/bench_pipeline.py
Optional: OVERRIDE env vars are respected via EnhancementSettings directly below.
"""

from __future__ import annotations

import os
import statistics
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kestrel_e88.config import EnhancementSettings  # noqa: E402
from kestrel_e88.services.enhance import FrameEnhancer  # noqa: E402

BENCH = Path("/tmp/kestrel_bench")


def extract_frames(raw: bytes) -> list[bytes]:
    frames = []
    for part in raw.split(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n")[1:]:
        end = part.find(b"\r\n--frame")
        if end == -1:
            end = part.rfind(b"\r\n")
        data = part[:end] if end != -1 else part.rstrip(b"\r\n")
        if data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9":
            frames.append(data)
    return frames


def metrics(img: np.ndarray) -> tuple[float, float, float]:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    lap = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    gx = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_64F, 0, 1, ksize=3)
    ten = float(np.mean(np.sqrt(gx * gx + gy * gy)))
    return lap, ten, float(gray.std())


def bench(frames: list[bytes], label: str, settings: EnhancementSettings, loops: int = 4) -> None:
    enhancer = FrameEnhancer(settings)
    for i in range(8):
        enhancer.enhance_jpeg(frames[i % len(frames)])
    samples: list[float] = []
    sizes: list[int] = []
    for _ in range(loops):
        for frame in frames:
            t0 = time.perf_counter()
            out = enhancer.enhance_jpeg(frame)
            samples.append((time.perf_counter() - t0) * 1000.0)
            sizes.append(len(out))
    ordered = sorted(samples)
    n = len(ordered)
    p = lambda q: ordered[min(n - 1, max(0, round(q * (n - 1))))]  # noqa: E731
    raw_m = [
        metrics(cv2.imdecode(np.frombuffer(f, np.uint8), cv2.IMREAD_COLOR)) for f in frames[::8]
    ]
    enh_m = [
        metrics(cv2.imdecode(np.frombuffer(enhancer.enhance_jpeg(f), np.uint8), cv2.IMREAD_COLOR))
        for f in frames[::8]
    ]
    print(
        f"{label}: n={n} mean={statistics.fmean(samples):.2f} p50={statistics.median(samples):.2f} "
        f"p95={p(0.95):.2f} p99={p(0.99):.2f} max={ordered[-1]:.2f} ms | "
        f"cap@22fps x{40.0 / p(0.95):.1f} | bytes={statistics.fmean(sizes):.0f} (raw {statistics.fmean(len(f) for f in frames):.0f}) | "
        f"lapvar={statistics.fmean(m[0] for m in raw_m):.1f}->{statistics.fmean(m[0] for m in enh_m):.1f} "
        f"ten={statistics.fmean(m[1] for m in raw_m):.2f}->{statistics.fmean(m[1] for m in enh_m):.2f} "
        f"std={statistics.fmean(m[2] for m in raw_m):.1f}->{statistics.fmean(m[2] for m in enh_m):.1f}"
    )


def main() -> None:
    frames = extract_frames((BENCH / "stream.bin").read_bytes())
    print(
        f"frames={len(frames)} resolution={cv2.imdecode(np.frombuffer(frames[0], np.uint8), cv2.IMREAD_COLOR).shape[1::-1]}"
    )
    bench(
        frames, "default (bilateral/clahe2.0/usm.55 edge0 color1 scale1 q82)", EnhancementSettings()
    )
    bench(frames, "gaussian denoise", EnhancementSettings(denoise="gaussian"))
    bench(frames, "2-stage edge=0.2", EnhancementSettings(edge_amount=0.2))
    bench(frames, "colour gain=1.08", EnhancementSettings(color_gain=1.08))
    bench(frames, "upscale 1.5x", EnhancementSettings(scale=1.5), loops=2)
    out_dir = BENCH / "vis3"
    out_dir.mkdir(exist_ok=True)
    out = FrameEnhancer().enhance_jpeg(frames[40])
    (out_dir / "enhanced.jpg").write_bytes(out)
    (out_dir / "raw.jpg").write_bytes(frames[40])
    print("saved", out_dir)


if __name__ == "__main__":
    main()
