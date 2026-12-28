"""Build README enhancement images from real captured E88 live frames.

Input : /tmp/kestrel_bench/live_raw/frame_*.jpg (133 real frames saved from
        the main /mjpeg stream while the drone was streaming)
Output: docs/enhance_raw.jpg, docs/enhance_default.jpg, docs/enhance_options.jpg

The before/after files are byte-exact frames (raw capture and the output of
the production FrameEnhancer() default). The options grid downscales eight
320x240 tiles and labels each with measured live-frame metrics.

Run from the repo root:  .venv/bin/python scratch/make_readme_images.py
"""

from __future__ import annotations

import shutil
import statistics
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kestrel_e88.config import EnhancementSettings  # noqa: E402
from kestrel_e88.services.enhance import FrameEnhancer  # noqa: E402

BENCH = Path("/tmp/kestrel_bench")
DOCS = ROOT / "docs"
RAW_FILES = sorted((BENCH / "live_raw").glob("frame_*.jpg"))
SAMPLE = [f.read_bytes() for f in RAW_FILES[::3]]  # 45 frames, matches benchmarks
HERO_INDEX = 60  # frame_060.jpg for the large before/after pair

WALL = (slice(40, 330), slice(20, 140))
WOOD = (slice(110, 350), slice(380, 620))
PIPE = (slice(20, 200), slice(120, 300))


def decode(data: bytes) -> np.ndarray:
    return simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=False, fastupsample=True)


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


def live_metrics(outputs: list[bytes]) -> dict[str, float]:
    """Metrics over a list of same-size output JPEGs for the 45 live frames."""
    wall_l, woods, grads = [], [], []
    for data in outputs:
        g = cv2.cvtColor(decode(data), cv2.COLOR_BGR2GRAY).astype(np.float32)
        wall_l.append(g[WALL])
        woods.append(g[WOOD])
        grads.append(float(np.abs(np.diff(g[PIPE], axis=1)).max()))
    ws = np.stack(wall_l)
    return {
        "wall_t": float(ws.std(axis=0).mean()),
        "wood_lap": float(np.mean([cv2.Laplacian(w, cv2.CV_32F).var() for w in woods])),
        "maxgrad": float(np.mean(grads)),
        "bytes": statistics.fmean(len(o) for o in outputs),
    }


def run_variant(fn, hero: bytes) -> tuple[dict[str, float], bytes]:
    for data in SAMPLE[:3]:
        fn(data)
    times, outs = [], []
    for data in SAMPLE:
        t0 = time.perf_counter()
        out = fn(data)
        times.append((time.perf_counter() - t0) * 1000.0)
        outs.append(out)
    ordered = sorted(times)
    metrics = live_metrics(outs)
    metrics["mean_ms"] = statistics.fmean(times)
    metrics["p95_ms"] = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return metrics, fn(hero)


def tile(
    img: np.ndarray,
    title: str,
    reason: str,
    stats: str,
    accent: tuple[int, int, int],
) -> np.ndarray:
    tw, th, bar = 320, 240, 62
    thumb = cv2.resize(img, (tw, th), interpolation=cv2.INTER_AREA)
    canvas = np.full((th + bar, tw, 3), (24, 18, 12), dtype=np.uint8)
    canvas[:th] = thumb
    cv2.putText(
        canvas, title, (10, th + 19), cv2.FONT_HERSHEY_SIMPLEX, 0.48, accent, 1, cv2.LINE_AA
    )
    cv2.putText(
        canvas,
        reason,
        (10, th + 36),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.36,
        (205, 210, 220),
        1,
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas,
        stats,
        (10, th + 52),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.36,
        (150, 200, 255),
        1,
        cv2.LINE_AA,
    )
    return canvas


def main() -> None:
    if not RAW_FILES:
        raise SystemExit("no live raw frames found in /tmp/kestrel_bench/live_raw")
    hero_raw = RAW_FILES[HERO_INDEX].read_bytes()
    DOCS.mkdir(exist_ok=True)

    default = FrameEnhancer().enhance_jpeg(hero_raw)
    shutil.copyfile(RAW_FILES[HERO_INDEX], DOCS / "enhance_raw.jpg")
    (DOCS / "enhance_default.jpg").write_bytes(default)
    print(f"hero raw frame_{HERO_INDEX:03d}.jpg: {len(hero_raw)} B -> default {len(default)} B")

    default_enhancer = FrameEnhancer()
    specs = [
        (
            "Enhanced — default",
            "clean wall, crisp edges, no halos",
            lambda d: default_enhancer.enhance_jpeg(d),
            (167, 243, 167),
        ),
        (
            "Old defaults (rejected)",
            "grainy wall, halos around pipes",
            old_defaults,
            (130, 140, 255),
        ),
        (
            "CLAHE 1.5 (rejected)",
            "tile banding + grain come back",
            lambda d: FrameEnhancer(EnhancementSettings(clahe_clip=1.5)).enhance_jpeg(d),
            (130, 140, 255),
        ),
        (
            "No coring (denoise=none)",
            "wall noise stays, edges sharpened",
            lambda d: FrameEnhancer(EnhancementSettings(denoise="none")).enhance_jpeg(d),
            (130, 140, 255),
        ),
        (
            "Bilateral base",
            "alternative edge-aware base layer",
            lambda d: FrameEnhancer(EnhancementSettings(denoise="bilateral")).enhance_jpeg(d),
            (235, 235, 235),
        ),
        (
            "Second-stage edge 0.3",
            "crisper wood; crunchier, off by default",
            lambda d: FrameEnhancer(EnhancementSettings(edge_amount=0.3)).enhance_jpeg(d),
            (235, 235, 235),
        ),
        (
            "Upscale 1.5x",
            "larger stream, no new real detail",
            lambda d: FrameEnhancer(EnhancementSettings(scale=1.5)).enhance_jpeg(d),
            (235, 235, 235),
        ),
        (
            "Chroma cleanup off",
            "colour noise stays visible on wall",
            lambda d: FrameEnhancer(EnhancementSettings(chroma_sigma=0.0)).enhance_jpeg(d),
            (235, 235, 235),
        ),
    ]

    raw_metrics = live_metrics([f.read_bytes() for f in sorted(RAW_FILES)[::3]])
    raw_metrics["mean_ms"] = 0.0
    raw_tiles = [
        tile(
            decode(hero_raw),
            "Raw /mjpeg (reference)",
            "untouched; switch to Raw to judge distance",
            f"0 ms · {raw_metrics['bytes'] / 1024:.1f} KB · wall {raw_metrics['wall_t']:.2f} | wood {raw_metrics['wood_lap']:.0f}",
            (255, 255, 255),
        )
    ]

    print(
        f"raw: bytes={raw_metrics['bytes']:.0f} wall_t={raw_metrics['wall_t']:.2f} "
        f"wood_lap={raw_metrics['wood_lap']:.1f} maxgrad={raw_metrics['maxgrad']:.0f}"
    )
    tiles = list(raw_tiles)
    for title, reason, fn, accent in specs:
        m, hero_out = run_variant(fn, hero_raw)
        print(
            f"{title:26s} mean={m['mean_ms']:.2f} p95={m['p95_ms']:.2f} ms bytes={m['bytes']:.0f} "
            f"wall_t={m['wall_t']:.2f} wood_lap={m['wood_lap']:.1f} maxgrad={m['maxgrad']:.0f}"
        )
        if title == "Upscale 1.5x":
            stats = f"{m['mean_ms']:.1f} ms · {m['bytes'] / 1024:.0f} KB · 960x720 output"
        else:
            stats = (
                f"{m['mean_ms']:.1f} ms · {m['bytes'] / 1024:.1f} KB · "
                f"wall {m['wall_t']:.2f} | wood {m['wood_lap']:.0f}"
            )
        tiles.append(tile(decode(hero_out), title, reason, stats, accent))

    pad, tw, th = 8, 320, 302
    cols, rows = 3, 3
    grid = np.full((pad + rows * (th + pad), pad + cols * (tw + pad), 3), (16, 11, 7), np.uint8)
    for index, t in enumerate(tiles):
        r, c = divmod(index, cols)
        y = pad + r * (th + pad)
        x = pad + c * (tw + pad)
        grid[y : y + th, x : x + tw] = t
    cv2.imwrite(str(DOCS / "enhance_options.jpg"), grid, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    print("wrote docs/enhance_raw.jpg docs/enhance_default.jpg docs/enhance_options.jpg")


if __name__ == "__main__":
    main()
