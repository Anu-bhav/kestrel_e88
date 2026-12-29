"""Diagnose and compare cleaner display-feed candidates on live frames.

Uses every 3rd frame from /tmp/kestrel_bench/live_now (90 current real E88
frames, 30 used) and renders side-by-side full frames + 100% crops for visual
inspection. Scratch experiment only.
"""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

ROOT = Path("/tmp/kestrel_bench")
RAW_DIR = Path("/tmp/kestrel_bench/live_now")
ALL_FILES = sorted(RAW_DIR.glob("frame_*.jpg"))
SAMPLE_INDEXES = list(range(0, len(ALL_FILES), 3))
FILES = [ALL_FILES[i] for i in SAMPLE_INDEXES]
RAW = [f.read_bytes() for f in FILES]
N = len(RAW)
OUT = ROOT / "fixfeed"
OUT.mkdir(exist_ok=True)

WALL = (slice(40, 320), slice(15, 200))
WOOD = (slice(90, 360), slice(450, 620))
EDGE = (slice(20, 360), slice(230, 430))


def decode(data: bytes) -> np.ndarray:
    return simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=False, fastupsample=True)


def gray_of(bgr: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)


def encode(bgr: np.ndarray, q: int = 88, sub: str = "420") -> bytes:
    return simplejpeg.encode_jpeg(bgr, quality=q, colorspace="BGR", colorsubsampling=sub, fastdct=False)


def _metrics_from_outs(outs: list[bytes]) -> dict[str, float]:
    wall_l, wall_a, wall_b, woods, grads = [], [], [], [], []
    for o in outs:
        bgr = decode(o)
        g = gray_of(bgr).astype(np.float32)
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
        wall_mean=float(np.mean([w.mean() for w in wall_l])),
        wood_mean=float(np.mean([w.mean() for w in woods])),
    )


def raw_metrics() -> dict[str, float]:
    m = _metrics_from_outs(RAW)
    m.update(mean_ms=0.0, p95_ms=0.0, bytes=statistics.fmean(len(d) for d in RAW))
    return m


def measure(label: str, fn, render: bool = False) -> dict[str, float]:
    for i in range(3):
        fn(RAW[i])
    times, outs = [], []
    for data in RAW:
        t0 = time.perf_counter()
        o = fn(data)
        times.append((time.perf_counter() - t0) * 1000.0)
        outs.append(o)
    s = sorted(times)
    m = _metrics_from_outs(outs)
    m.update(
        mean_ms=statistics.fmean(s),
        p95_ms=s[int(0.95 * (N - 1))],
        bytes=statistics.fmean(len(o) for o in outs),
    )
    print(
        f"{label:30s} mean={m['mean_ms']:5.2f} p95={m['p95_ms']:5.2f} ms bytes={m['bytes']:6.0f} | "
        f"wall_t={m['wall_t']:5.2f} wall_s={m['wall_s']:5.2f} wall_ct={m['wall_ct']:5.2f} "
        f"wood_lap={m['wood_lap']:6.1f} maxgrad={m['maxgrad']:5.0f} "
        f"wall_mean={m['wall_mean']:5.1f} wood_mean={m['wood_mean']:5.1f}",
        flush=True,
    )
    if render:
        (OUT / f"{label}__f000.jpg").write_bytes(outs[0])
    return m


def pipeline(
    *,
    luma_mode: str = "nlm",
    luma_h: float = 5.0,
    search: int = 7,
    bilateral_d: int = 9,
    bilateral_sc: float = 40.0,
    bilateral_ss: int = 9,
    chroma_sigma: float = 2.5,
    usm_sigma: float = 1.2,
    usm_amount: float = 0.25,
    usm_thr: float = 6.0,
    contrast: float = 1.03,
    q: int = 88,
    sub: str = "420",
    decode_fn=decode,
):
    def run(data: bytes) -> bytes:
        bgr = decode_fn(data)
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        luma, a_ch, b_ch = cv2.split(lab)
        if luma_mode == "nlm":
            luma = cv2.fastNlMeansDenoising(luma, None, luma_h, 7, search)
        elif luma_mode == "bilateral":
            luma = cv2.bilateralFilter(luma, bilateral_d, bilateral_sc, bilateral_ss)
        elif luma_mode == "gauss":
            luma = cv2.GaussianBlur(luma, (0, 0), luma_h)
        lf = luma.astype(np.float32)
        if usm_amount > 0:
            base = cv2.GaussianBlur(lf, (0, 0), usm_sigma)
            detail = lf - base
            gate = np.clip((np.abs(detail) - usm_thr * 0.5) / usm_thr, 0.0, 1.0)
            lf = lf + detail * gate * usm_amount
        if contrast != 1.0:
            lf = 128.0 + (lf - 128.0) * contrast
        luma = np.clip(lf + 0.5, 0, 255).astype(np.uint8)
        if chroma_sigma > 0:
            a_ch = cv2.GaussianBlur(a_ch, (0, 0), chroma_sigma)
            b_ch = cv2.GaussianBlur(b_ch, (0, 0), chroma_sigma)
        out = cv2.cvtColor(cv2.merge([luma, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
        return encode(out, q, sub)

    return run


def make_compare(label: str) -> None:
    raw_img = decode(RAW[0])
    cand = decode((OUT / f"{label}__f000.jpg").read_bytes())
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
    path = OUT / f"compare_{label}.jpg"
    cv2.imwrite(str(path), sheet, [cv2.IMWRITE_JPEG_QUALITY, 95])


if __name__ == "__main__":
    print(f"frames: {len(ALL_FILES)} -> {N} sampled")
    m = raw_metrics()
    print(
        f"{'raw_live':30s} bytes={m['bytes']:6.0f} | wall_t={m['wall_t']:5.2f} wall_s={m['wall_s']:5.2f} "
        f"wall_ct={m['wall_ct']:5.2f} wood_lap={m['wood_lap']:6.1f} maxgrad={m['maxgrad']:5.0f} "
        f"wall_mean={m['wall_mean']:5.1f} wood_mean={m['wood_mean']:5.1f}"
    )
    print("-" * 160, flush=True)

    from kestrel_e88.services.enhance import FrameEnhancer

    enh = FrameEnhancer()
    variants: list[tuple[str, object, bool]] = [
        ("current_default", lambda d: enh.enhance_jpeg(d), False),
        ("nlm6_u35_t5_c35", pipeline(luma_h=6, usm_amount=0.35, usm_thr=5, chroma_sigma=3.5), True),
        ("nlm6_u50_t4_c35", pipeline(luma_h=6, usm_amount=0.50, usm_thr=4, chroma_sigma=3.5), True),
        ("nlm8_u35_t5_c35", pipeline(luma_h=8, usm_amount=0.35, usm_thr=5, chroma_sigma=3.5), True),
        ("nlm8_u50_t4_c35", pipeline(luma_h=8, usm_amount=0.50, usm_thr=4, chroma_sigma=3.5), True),
        ("nlm10_u50_t4_c35", pipeline(luma_h=10, usm_amount=0.50, usm_thr=4, chroma_sigma=3.5), True),
        ("nlm12_u50_t4_c35", pipeline(luma_h=12, usm_amount=0.50, usm_thr=4, chroma_sigma=3.5), False),
        ("nlm8_s11_u35_t5_c35", pipeline(luma_h=8, search=11, usm_amount=0.35, usm_thr=5, chroma_sigma=3.5), True),
        ("nlm8_u35_t5_c45", pipeline(luma_h=8, usm_amount=0.35, usm_thr=5, chroma_sigma=4.5), False),
        ("nlm8_u35_t5_c35_q90_420", pipeline(luma_h=8, usm_amount=0.35, usm_thr=5, chroma_sigma=3.5, q=90), False),
        ("nlm8_u35_t5_c35_q90_444", pipeline(luma_h=8, usm_amount=0.35, usm_thr=5, chroma_sigma=3.5, q=90, sub="444"), False),
        ("nlm8_u35_t5_c35_q92_444", pipeline(luma_h=8, usm_amount=0.35, usm_thr=5, chroma_sigma=3.5, q=92, sub="444"), False),
        ("nlm4_u35_t5_c35", pipeline(luma_h=4, usm_amount=0.35, usm_thr=5, chroma_sigma=3.5), False),
        ("nlm8_nousm_c35", pipeline(luma_h=8, usm_amount=0.0, chroma_sigma=3.5), False),
        ("bilateral_sc60", pipeline(luma_mode="bilateral", bilateral_d=11, bilateral_sc=60, bilateral_ss=11, usm_amount=0.25, usm_thr=6), False),
    ]
    for label, fn, render in variants:
        measure(label, fn, render)
    for label, _, render in variants:
        if render:
            make_compare(label)
    print("done: renders in", OUT)
