"""Test motion-adaptive temporal cleanup on consecutive live E88 frames.

Uses all 90 consecutive frames in /tmp/kestrel_bench/live_now (real 21.9 fps
feed). Compares spatial NLM only against temporal-blended variants and checks
ghosting on a synthetic 3 px/frame pan. Scratch experiment only.
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

RAW_DIR = Path("/tmp/kestrel_bench/live_now")
ALL_FILES = sorted(RAW_DIR.glob("frame_*.jpg"))
RAW = [f.read_bytes() for f in ALL_FILES]
N = len(RAW)
OUT = Path("/tmp/kestrel_bench/fixfeed")
OUT.mkdir(exist_ok=True)

WALL = (slice(40, 320), slice(15, 200))
WOOD = (slice(90, 360), slice(450, 620))
EDGE = (slice(20, 360), slice(230, 430))


def decode(data: bytes) -> np.ndarray:
    return simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=False, fastupsample=True)


def encode(bgr: np.ndarray, q: int = 88, sub: str = "420") -> bytes:
    return simplejpeg.encode_jpeg(bgr, quality=q, colorspace="BGR", colorsubsampling=sub, fastdct=False)


def _metrics_from_outs(outs: list[bytes]) -> dict[str, float]:
    wall_l, wall_a, wall_b, woods, grads = [], [], [], [], []
    for o in outs:
        bgr = decode(o)
        g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
        wall_l.append(g[WALL])
        woods.append(g[WOOD])
        grads.append(float(np.abs(np.diff(g[EDGE], axis=1)).max()))
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        wall_a.append(lab[WALL][:, :, 1].astype(np.float32))
        wall_b.append(lab[WALL][:, :, 2].astype(np.float32))
    ws = np.stack(wall_l)
    return dict(
        wall_t=float(ws.std(axis=0).mean()),
        wall_s=float(np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in ws])),
        wall_ct=float(max(np.stack(wall_a).std(axis=0).mean(), np.stack(wall_b).std(axis=0).mean())),
        wood_lap=float(np.mean([cv2.Laplacian(w, cv2.CV_32F).var() for w in woods])),
        maxgrad=float(np.mean(grads)),
        bytes=statistics.fmean(len(o) for o in outs),
    )


class Cleaner:
    def __init__(
        self,
        *,
        h: float = 6.0,
        search: int = 7,
        alpha: float = 0.0,
        lo: float = 2.0,
        hi: float = 10.0,
        chroma_sigma: float = 3.5,
        chroma_alpha: float = 0.0,
        usm_sigma: float = 1.2,
        usm_amount: float = 0.35,
        usm_thr: float = 5.0,
        contrast: float = 1.03,
        q: int = 88,
    ) -> None:
        self.h = h
        self.search = search
        self.alpha = alpha
        self.lo = lo
        self.hi = hi
        self.chroma_sigma = chroma_sigma
        self.chroma_alpha = chroma_alpha
        self.usm_sigma = usm_sigma
        self.usm_amount = usm_amount
        self.usm_thr = usm_thr
        self.contrast = contrast
        self.q = q
        self.prev_l: np.ndarray | None = None

    def reset(self) -> None:
        self.prev_l = None

    def __call__(self, data: bytes) -> bytes:
        bgr = decode(data)
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        luma, a_ch, b_ch = cv2.split(lab)
        cur = cv2.fastNlMeansDenoising(luma, None, self.h, 7, self.search).astype(np.float32)
        if self.alpha > 0 and self.prev_l is not None and self.prev_l.shape == cur.shape:
            diff = np.abs(cur - self.prev_l)
            trust = np.clip((self.hi - diff) / max(self.hi - self.lo, 1e-6), 0.0, 1.0)
            w = self.alpha * trust
            out_l = self.prev_l * w + cur * (1.0 - w)
        else:
            out_l = cur
        self.prev_l = out_l
        lf = out_l
        if self.usm_amount > 0:
            base = cv2.GaussianBlur(lf, (0, 0), self.usm_sigma)
            detail = lf - base
            gate = np.clip((np.abs(detail) - self.usm_thr * 0.5) / self.usm_thr, 0.0, 1.0)
            lf = lf + detail * gate * self.usm_amount
        if self.contrast != 1.0:
            lf = 128.0 + (lf - 128.0) * self.contrast
        out_u8 = np.clip(lf + 0.5, 0, 255).astype(np.uint8)
        if self.chroma_sigma > 0:
            a_ch = cv2.GaussianBlur(a_ch, (0, 0), self.chroma_sigma)
            b_ch = cv2.GaussianBlur(b_ch, (0, 0), self.chroma_sigma)
        out = cv2.cvtColor(cv2.merge([out_u8, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
        return encode(out, self.q)


def run_seq(label: str, cleaner: Cleaner, frames: list[bytes], skip_warmup: int = 0) -> list[bytes]:
    outs = []
    times = []
    for data in frames:
        t0 = time.perf_counter()
        o = cleaner(data)
        times.append((time.perf_counter() - t0) * 1000.0)
        outs.append(o)
    m = _metrics_from_outs(outs[skip_warmup:])
    s = sorted(times)
    print(
        f"{label:32s} mean={statistics.fmean(s):5.2f} p95={s[int(0.95 * (N - 1))]:5.2f} ms "
        f"bytes={m['bytes']:6.0f} | wall_t={m['wall_t']:5.2f} wall_s={m['wall_s']:5.2f} "
        f"wall_ct={m['wall_ct']:5.2f} wood_lap={m['wood_lap']:6.1f} maxgrad={m['maxgrad']:5.0f}",
        flush=True,
    )
    return outs


def save_compare(label: str, outs: list[bytes], idx: int = 45) -> None:
    raw_img = decode(RAW[idx])
    cand = decode(outs[idx])
    top = np.hstack([raw_img, cand])
    cv2.putText(top, "RAW", (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2, cv2.LINE_AA)
    cv2.putText(top, label, (648, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2, cv2.LINE_AA)
    crops = []
    for name, img in (("raw", raw_img), (label, cand)):
        row = np.hstack([img[WALL][:240], img[EDGE][:240, :300], img[WOOD][:240, :200]])
        pad = np.zeros((row.shape[0], top.shape[1] - row.shape[1], 3), dtype=np.uint8)
        row = np.hstack([row, pad])
        cv2.putText(row, name, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2, cv2.LINE_AA)
        crops.append(row)
    sheet = np.vstack([top, *crops])
    cv2.imwrite(str(OUT / f"temporal_{label}.jpg"), sheet, [cv2.IMWRITE_JPEG_QUALITY, 95])


def ghost_test() -> None:
    """Simulate a 3 px/frame rightward pan from frame 0 and compare temporal
    output with the spatial-only output of the same shifted input."""
    base = decode(RAW[0]).astype(np.float32)
    frames = []
    for k in range(8):
        sh = np.float32(3 * k)
        mat = np.array([[1, 0, sh], [0, 1, 0]], dtype=np.float32)
        shifted = cv2.warpAffine(base, mat, (640, 480), borderMode=cv2.BORDER_REFLECT)
        frames.append(shifted.astype(np.uint8))
    # encode as jpeg so both pipelines decode real compressed frames
    jpegs = [encode(f, 88) for f in frames]

    spatial = Cleaner(alpha=0.0)
    temporal = Cleaner(alpha=0.6)
    s_outs = [decode(spatial(d)) for d in jpegs]
    t_outs = [decode(temporal(d)) for d in jpegs]
    for k in (4, 7):
        diff = np.abs(s_outs[k].astype(np.float32) - t_outs[k].astype(np.float32))
        print(
            f"  pan frame {k}: temporal vs spatial MAE={diff.mean():.3f} p99={np.percentile(diff, 99):.1f} "
            f"max={diff.max():.0f}"
        )


if __name__ == "__main__":
    raw_m = _metrics_from_outs(RAW)
    print(
        f"raw ({N} frames) bytes={raw_m['bytes']:6.0f} | wall_t={raw_m['wall_t']:5.2f} "
        f"wall_s={raw_m['wall_s']:5.2f} wall_ct={raw_m['wall_ct']:5.2f} "
        f"wood_lap={raw_m['wood_lap']:6.1f} maxgrad={raw_m['maxgrad']:5.0f}"
    )
    print("-" * 140, flush=True)
    variants = [
        ("spatial_h6", Cleaner(alpha=0.0)),
        ("temp_a40_lo2_hi10", Cleaner(alpha=0.4)),
        ("temp_a55_lo2_hi10", Cleaner(alpha=0.55)),
        ("temp_a55_lo3_hi12", Cleaner(alpha=0.55, lo=3.0, hi=12.0)),
        ("temp_a55_h8", Cleaner(alpha=0.55, h=8.0)),
        ("temp_a55_h6_s11", Cleaner(alpha=0.55, search=11)),
    ]
    outs_by = {}
    for label, cleaner in variants:
        outs = run_seq(label, cleaner, RAW, skip_warmup=3)
        outs_by[label] = outs
    save_compare("spatial_h6", outs_by["spatial_h6"])
    save_compare("temp_a55_lo2_hi10", outs_by["temp_a55_lo2_hi10"])
    save_compare("temp_a55_h8", outs_by["temp_a55_h8"])
    print("ghost simulation:")
    ghost_test()
