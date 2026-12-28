"""Render comparison contact sheets from experiment outputs.

Usage:
  python make_sheet.py <out_name> <frame_idx> <mode:full|wall|wood> <label> [<label> ...]
Labels prefixed with "raw" load the original live raw frame; others load
/tmp/kestrel_bench/exp3/<label>__f<idx>.jpg.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path("/tmp/kestrel_bench")
EXP = ROOT / os.environ.get("EXP_DIR", "exp3")
OUT_DIR = Path("/mnt/c/Users/User/AppData/Local/Temp/opencode")
RAW_FILES = sorted((ROOT / "live_raw").glob("frame_*.jpg"))[::3]

BOXES = {
    "full": (0, 480, 0, 640, 1.0, 2),
    "wall": (40, 200, 30, 150, 3.0, 2),
    "wood": (120, 320, 380, 620, 2.0, 2),
    "pipe": (0, 240, 130, 350, 2.0, 2),
}


def load(label: str, idx: int) -> np.ndarray:
    if label == "raw":
        return cv2.imread(str(RAW_FILES[idx]))
    return cv2.imread(str(EXP / f"{label}__f{idx:03d}.jpg"))


def main() -> None:
    out_name, idx_s, mode, *labels = sys.argv[1:]
    idx = int(idx_s)
    y0, y1, x0, x1, scale, cols = BOXES[mode]
    tw = int((x1 - x0) * scale)
    th = int((y1 - y0) * scale)
    bar = 28
    interp = cv2.INTER_NEAREST if scale > 1.0 else cv2.INTER_AREA
    tiles = []
    for lab in labels:
        img = load(lab, idx)
        if img is None:
            raise SystemExit(f"missing frame for {lab} idx={idx}")
        crop = img[y0:y1, x0:x1]
        if scale != 1.0:
            crop = cv2.resize(crop, (tw, th), interpolation=interp)
        else:
            crop = crop[:th, :tw]
        canvas = np.full((th + bar, tw, 3), (20, 20, 20), np.uint8)
        canvas[:th] = crop
        color = (120, 255, 120) if lab == "raw" else (235, 235, 235)
        cv2.putText(
            canvas,
            f"{lab}  f{idx}",
            (6, th + 20),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45 if tw < 500 else 0.6,
            color,
            1,
            cv2.LINE_AA,
        )
        tiles.append(canvas)
    cols = min(cols, len(tiles))
    rows = (len(tiles) + cols - 1) // cols
    W = cols * tw + (cols + 1) * 6
    H = rows * (th + bar) + (rows + 1) * 6
    grid = np.full((H, W, 3), (10, 10, 10), np.uint8)
    for i, t in enumerate(tiles):
        r, c = divmod(i, cols)
        y = 6 + r * (th + bar + 6)
        x = 6 + c * (tw + 6)
        grid[y : y + th + bar, x : x + tw] = t
    out = OUT_DIR / out_name
    cv2.imwrite(str(out), grid, [cv2.IMWRITE_JPEG_QUALITY, 93])
    print(out, grid.shape)


if __name__ == "__main__":
    main()
