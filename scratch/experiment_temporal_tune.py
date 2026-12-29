"""Tune edge sharpening and chroma sigma for the temporal NLM cleaner.

Also reports structure-preservation metrics on the wood slats (vertical
gradient strength and gradient-map correlation with the raw frame) and renders
2x zoomed crops for visual inspection. Scratch experiment only.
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


class Cleaner:
    def __init__(
        self,
        *,
        h: float = 6.0,
        search: int = 7,
        alpha: float = 0.55,
        lo: float = 2.0,
        hi: float = 10.0,
        chroma_sigma: float = 3.5,
        usm_sigma: float = 1.2,
        usm_amount: float = 0.35,
        usm_thr: float = 5.0,
        contrast: float = 1.03,
        q: int = 88,
    ) -> None:
        self.__dict__.update(locals())
        self.prev_l: np.ndarray | None = None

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


def metrics(label: str, outs: list[bytes]) -> None:
    wall_l, wall_a, wall_b, woods, grads, wood_dy, edge_corr = [], [], [], [], [], [], []
    raw_dec = [decode(d) for d in RAW]
    for raw_bgr, o in zip(raw_dec, outs):
        bgr = decode(o)
        g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
        gr = cv2.cvtColor(raw_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
        wall_l.append(g[WALL])
        woods.append(g[WOOD])
        grads.append(float(np.abs(np.diff(g[EDGE], axis=1)).max()))
        wood_dy.append(float(np.abs(np.diff(g[WOOD], axis=0)).mean()))
        gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
        mag = np.sqrt(gx * gx + gy * gy)
        gxr = cv2.Sobel(gr, cv2.CV_32F, 1, 0, ksize=3)
        gyr = cv2.Sobel(gr, cv2.CV_32F, 0, 1, ksize=3)
        magr = np.sqrt(gxr * gxr + gyr * gyr)
        a = mag[WOOD].ravel()
        b = magr[WOOD].ravel()
        edge_corr.append(float(np.corrcoef(a, b)[0, 1]))
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        wall_a.append(lab[WALL][:, :, 1].astype(np.float32))
        wall_b.append(lab[WALL][:, :, 2].astype(np.float32))
    ws = np.stack(wall_l)
    m = dict(
        bytes=statistics.fmean(len(o) for o in outs),
        wall_t=float(ws.std(axis=0).mean()),
        wall_s=float(np.mean([cv2.Laplacian(w, cv2.CV_32F).std() for w in ws])),
        wall_ct=float(max(np.stack(wall_a).std(axis=0).mean(), np.stack(wall_b).std(axis=0).mean())),
        wood_lap=float(np.mean([cv2.Laplacian(w, cv2.CV_32F).var() for w in woods])),
        maxgrad=float(np.mean(grads)),
        wood_dy=float(statistics.fmean(wood_dy)),
        edge_corr=float(statistics.fmean(edge_corr)),
    )
    print(
        f"{label:24s} bytes={m['bytes']:6.0f} | wall_t={m['wall_t']:5.2f} wall_s={m['wall_s']:5.2f} "
        f"wall_ct={m['wall_ct']:5.2f} wood_lap={m['wood_lap']:6.1f} maxgrad={m['maxgrad']:5.0f} "
        f"wood_dy={m['wood_dy']:5.2f} edge_corr={m['edge_corr']:.3f}",
        flush=True,
    )


def run(label: str, cleaner: Cleaner) -> list[bytes]:
    times, outs = [], []
    for data in RAW:
        t0 = time.perf_counter()
        o = cleaner(data)
        times.append((time.perf_counter() - t0) * 1000.0)
        outs.append(o)
    s = sorted(times)
    print(f"  time mean={statistics.fmean(s):.2f} p95={s[int(0.95 * (N - 1))]:.2f} ms")
    metrics(label, outs)
    return outs


def zoom_sheet(items: list[tuple[str, bytes]]) -> None:
    # 2x nearest crops of wall, outlet, wood for visual sharpening judgement.
    regs = [
        (slice(60, 200), slice(40, 180)),
        (slice(190, 330), slice(170, 310)),
        (slice(150, 290), slice(470, 610)),
    ]
    rows = []
    for name, jpg in items:
        img = decode(jpg)
        tiles = [cv2.resize(img[r], None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST) for r in regs]
        row = np.hstack(tiles)
        cv2.putText(row, name, (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2, cv2.LINE_AA)
        rows.append(row)
    sheet = np.vstack(rows)
    cv2.imwrite(str(OUT / "zoom_sheet.jpg"), sheet, [cv2.IMWRITE_JPEG_QUALITY, 95])
    print("zoom sheet:", sheet.shape)


if __name__ == "__main__":
    raw_m = metrics("raw", RAW)
    from kestrel_e88.services.enhance import FrameEnhancer

    cur = FrameEnhancer()
    cur_outs = [cur.enhance_jpeg(d) for d in RAW]
    metrics("current_default", cur_outs)
    variants = [
        ("temp_r12_u50_t4", Cleaner(usm_sigma=1.2, usm_amount=0.50, usm_thr=4.0)),
        ("temp_r12_u70_t3", Cleaner(usm_sigma=1.2, usm_amount=0.70, usm_thr=3.0)),
        ("temp_r14_u60_t3", Cleaner(usm_sigma=1.4, usm_amount=0.60, usm_thr=3.0)),
        ("temp_r16_u60_t3", Cleaner(usm_sigma=1.6, usm_amount=0.60, usm_thr=3.0)),
        ("temp_r16_u50_t2", Cleaner(usm_sigma=1.6, usm_amount=0.50, usm_thr=2.0)),
        ("temp_r14_u60_t3_c40", Cleaner(usm_sigma=1.4, usm_amount=0.60, usm_thr=3.0, chroma_sigma=4.0)),
    ]
    outs = {}
    for label, cleaner in variants:
        print(label)
        outs[label] = run(label, cleaner)
    zoom_sheet([
        ("raw", RAW[45]),
        ("current_default", cur_outs[45]),
        ("temp_r12_u50_t4", outs["temp_r12_u50_t4"][45]),
        ("temp_r12_u70_t3", outs["temp_r12_u70_t3"][45]),
        ("temp_r14_u60_t3", outs["temp_r14_u60_t3"][45]),
        ("temp_r16_u60_t3", outs["temp_r16_u60_t3"][45]),
        ("temp_r16_u50_t2", outs["temp_r16_u50_t2"][45]),
    ])
