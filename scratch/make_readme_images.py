"""Build README enhancement images from real captured E88 live frames.

Input : /tmp/kestrel_bench/live_now/frame_*.jpg (90 consecutive real frames
        saved from the main /mjpeg stream, 21.9 fps, lights on)
Output: docs/enhance_raw.jpg, docs/enhance_default.jpg, docs/enhance_options.jpg

The before/after files are byte-exact frame 45 (raw capture and the output of
the production FrameEnhancer() default after sequentially processing frames
0..45, matching live streaming). The options grid downscales nine 320x240
tiles and labels each with measured live-frame metrics.

Run from the repo root:  .venv/bin/python scratch/make_readme_images.py
"""

from __future__ import annotations

import shutil
import statistics
import sys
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
RAW_FILES = sorted((BENCH / "live_now").glob("frame_*.jpg"))
RAW = [f.read_bytes() for f in RAW_FILES]
HERO_INDEX = 45  # frame_045.jpg for the before/after pair and grid tiles

WALL = (slice(40, 320), slice(15, 200))
WOOD = (slice(90, 360), slice(450, 620))
EDGE = (slice(20, 360), slice(230, 430))


def decode(data: bytes) -> np.ndarray:
    return simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=False, fastupsample=True)


def live_metrics(outputs: list[bytes]) -> dict[str, float]:
    """Metrics over a list of same-size output JPEGs for all live frames."""
    wall_l, woods, grads, wood_dy = [], [], [], []
    for data in outputs:
        g = cv2.cvtColor(decode(data), cv2.COLOR_BGR2GRAY).astype(np.float32)
        wall_l.append(g[WALL])
        woods.append(g[WOOD])
        grads.append(float(np.abs(np.diff(g[EDGE], axis=1)).max()))
        wood_dy.append(float(np.abs(np.diff(g[WOOD], axis=0)).mean()))
    ws = np.stack(wall_l)
    return {
        "wall_t": float(ws.std(axis=0).mean()),
        "wall_s": float(np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in ws])),
        "wood_lap": float(np.mean([cv2.Laplacian(w, cv2.CV_32F).var() for w in woods])),
        "wood_dy": float(statistics.fmean(wood_dy)),
        "maxgrad": float(np.mean(grads)),
        "bytes": statistics.fmean(len(o) for o in outputs),
    }


def run_variant(make_enhancer) -> tuple[dict[str, float], list[bytes]]:
    enhancer = make_enhancer()
    outs = [enhancer.enhance_jpeg(data) for data in RAW]
    return live_metrics(outs), outs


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
        0.35,
        (150, 200, 255),
        1,
        cv2.LINE_AA,
    )
    return canvas


def main() -> None:
    if not RAW_FILES:
        raise SystemExit("no live raw frames found in /tmp/kestrel_bench/live_now")
    hero_raw = RAW[HERO_INDEX]
    DOCS.mkdir(exist_ok=True)

    default_metrics, default_outs = run_variant(lambda: FrameEnhancer())
    default = default_outs[HERO_INDEX]
    shutil.copyfile(RAW_FILES[HERO_INDEX], DOCS / "enhance_raw.jpg")
    (DOCS / "enhance_default.jpg").write_bytes(default)
    print(
        f"hero raw frame_{HERO_INDEX:03d}.jpg: {len(hero_raw)} B -> default {len(default)} B; "
        f"wall_t={default_metrics['wall_t']:.2f} wall_s={default_metrics['wall_s']:.2f} "
        f"wood_lap={default_metrics['wood_lap']:.1f} wood_dy={default_metrics['wood_dy']:.2f} "
        f"maxgrad={default_metrics['maxgrad']:.0f}"
    )

    specs = [
        (
            "Enhanced — default",
            "clean wall; wood slats stay crisp",
            lambda: FrameEnhancer(),
            (167, 243, 167),
        ),
        (
            "Old Gaussian defaults",
            "barely cut temporal wall grain",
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
            (130, 140, 255),
        ),
        (
            "Spatial NLM only",
            "no temporal blend; wall grain stays",
            lambda: FrameEnhancer(EnhancementSettings(temporal_alpha=0.0)),
            (235, 235, 235),
        ),
        (
            "NLM h=2 (gentler)",
            "keeps more texture, slightly grainy",
            lambda: FrameEnhancer(EnhancementSettings(nlmeans_h=2.0)),
            (235, 235, 235),
        ),
        (
            "NLM h=10 (rejected)",
            "over-smoothed wood slats",
            lambda: FrameEnhancer(EnhancementSettings(nlmeans_h=10.0)),
            (130, 140, 255),
        ),
        (
            "Edge sharpen off",
            "soft slats and frame edges",
            lambda: FrameEnhancer(EnhancementSettings(usm_amount=0.0)),
            (235, 235, 235),
        ),
        (
            "CLAHE 1.5 (rejected)",
            "wall grain + halos come back",
            lambda: FrameEnhancer(EnhancementSettings(clahe_clip=1.5)),
            (130, 140, 255),
        ),
        (
            "Upscale 1.5x",
            "larger stream, no new real detail",
            lambda: FrameEnhancer(EnhancementSettings(scale=1.5)),
            (235, 235, 235),
        ),
    ]

    raw_metrics = live_metrics(RAW)
    print(
        f"raw: bytes={raw_metrics['bytes']:.0f} wall_t={raw_metrics['wall_t']:.2f} "
        f"wall_s={raw_metrics['wall_s']:.2f} wood_lap={raw_metrics['wood_lap']:.1f} "
        f"wood_dy={raw_metrics['wood_dy']:.2f} maxgrad={raw_metrics['maxgrad']:.0f}"
    )

    def stats_line(m: dict[str, float]) -> str:
        return (
            f"{m['bytes'] / 1024:.1f} KB · wall {m['wall_t']:.2f} · "
            f"slats {m['wood_dy']:.2f}"
        )

    tiles = [
        tile(
            decode(hero_raw),
            "Raw /mjpeg (reference)",
            "untouched; console default",
            "0 ms · " + stats_line(raw_metrics),
            (255, 255, 255),
        )
    ]
    for title, reason, make_enhancer, accent in specs:
        m, outs = run_variant(make_enhancer)
        print(
            f"{title:24s} bytes={m['bytes']:.0f} wall_t={m['wall_t']:.2f} "
            f"wall_s={m['wall_s']:.2f} wood_lap={m['wood_lap']:.1f} "
            f"wood_dy={m['wood_dy']:.2f} maxgrad={m['maxgrad']:.0f}"
        )
        if title.startswith("Upscale"):
            stats = f"{m['bytes'] / 1024:.0f} KB · 960x720 output"
        else:
            stats = stats_line(m)
        tiles.append(tile(decode(outs[HERO_INDEX]), title, reason, stats, accent))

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
