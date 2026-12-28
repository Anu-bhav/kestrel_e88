"""Round 2: finalist enhancement configs with L-only denoise, quality + timing."""
from __future__ import annotations

import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

cv2.setNumThreads(1)
BENCH = Path("/tmp/kestrel_bench")


def extract_frames(raw: bytes) -> list[bytes]:
    frames = []
    for p in raw.split(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n")[1:]:
        end = p.find(b"\r\n--frame")
        if end == -1:
            end = p.rfind(b"\r\n")
        data = p[:end] if end != -1 else p.rstrip(b"\r\n")
        if data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9":
            frames.append(data)
    return frames


FRAMES = extract_frames((BENCH / "stream.bin").read_bytes())


def enhance(
    data: bytes,
    *,
    denoise: str,
    sigma: float = 0.6,
    bilat_d: int = 5,
    bilat_sc: int = 25,
    bilat_ss: int = 5,
    clip: float = 2.0,
    tiles: int = 8,
    usm_r: float = 1.0,
    usm_a: float = 0.55,
    usm_thr: int = 2,
    usm2_r: float = 0.0,
    usm2_a: float = 0.0,
    quality: int = 82,
) -> bytes:
    bgr = simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=True, fastupsample=True)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    if denoise == "bilateral":
        l_ch = cv2.bilateralFilter(l_ch, bilat_d, bilat_sc, bilat_ss)
    elif denoise == "gauss":
        l_ch = cv2.GaussianBlur(l_ch, (0, 0), sigma)
    l_ch = cv2.createCLAHE(clipLimit=clip, tileGridSize=(tiles, tiles)).apply(l_ch)
    if usm_a > 0:
        blur = cv2.GaussianBlur(l_ch, (0, 0), usm_r)
        sharp = cv2.addWeighted(l_ch, 1.0 + usm_a, blur, -usm_a, 0)
        if usm_thr > 0:
            mask = cv2.compare(cv2.absdiff(sharp, l_ch), usm_thr, cv2.CMP_GE)
            l_ch = np.where(mask > 0, sharp, l_ch).astype(np.uint8)
        else:
            l_ch = sharp
    if usm2_a > 0:
        blur = cv2.GaussianBlur(l_ch, (0, 0), usm2_r)
        l_ch = cv2.addWeighted(l_ch, 1.0 + usm2_a, blur, -usm2_a, 0)
    out = cv2.cvtColor(cv2.merge([l_ch, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    return simplejpeg.encode_jpeg(out, quality=quality, colorspace="BGR", colorsubsampling="420", fastdct=True)


CANDS = {
    "A_bilatL2.0_usm0.55_q82": dict(denoise="bilateral", bilat_sc=25, clip=2.0, usm_a=0.55, usm_thr=2, quality=82),
    "B_bilatL1.8_usm0.5_q82": dict(denoise="bilateral", bilat_sc=20, clip=1.8, usm_a=0.5, usm_thr=3, quality=82),
    "C_gaussL0.8_usm0.55_q82": dict(denoise="gauss", sigma=0.8, clip=2.0, usm_a=0.55, usm_thr=2, quality=82),
    "D_gaussL1.0_usm0.6_q82": dict(denoise="gauss", sigma=1.0, clip=2.0, usm_a=0.6, usm_thr=3, quality=82),
    "E_bilatL_2stage_q82": dict(denoise="bilateral", bilat_sc=25, clip=2.0, usm_a=0.5, usm_thr=2, usm2_r=0.6, usm2_a=0.2, quality=82),
    "F_bilatL7_2.0_0.55_q82": dict(denoise="bilateral", bilat_d=7, bilat_sc=25, bilat_ss=7, clip=2.0, usm_a=0.55, usm_thr=2, quality=82),
    "A_q85": dict(denoise="bilateral", bilat_sc=25, clip=2.0, usm_a=0.55, usm_thr=2, quality=85),
    "A_q80": dict(denoise="bilateral", bilat_sc=25, clip=2.0, usm_a=0.55, usm_thr=2, quality=80),
}


def metrics(img: np.ndarray) -> dict[str, float]:
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    lap = cv2.Laplacian(g, cv2.CV_64F)
    gx = cv2.Sobel(g, cv2.CV_64F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_64F, 0, 1, ksize=3)
    ten = float(np.mean(np.sqrt(gx * gx + gy * gy)))
    hist = cv2.calcHist([g], [0], None, [256], [0, 256]).ravel()
    p = hist / hist.sum()
    p = p[p > 0]
    return {
        "lapvar": float(lap.var()),
        "ten": ten,
        "std": float(g.std()),
        "ent": float(-(p * np.log2(p)).sum()),
    }


raw_m = [metrics(cv2.imdecode(np.frombuffer(f, np.uint8), cv2.IMREAD_COLOR)) for f in FRAMES[::10]]
print(f"raw avg: lapvar={statistics.fmean(m['lapvar'] for m in raw_m):.1f} ten={statistics.fmean(m['ten'] for m in raw_m):.2f} std={statistics.fmean(m['std'] for m in raw_m):.1f} ent={statistics.fmean(m['ent'] for m in raw_m):.2f}")

out_dir = BENCH / "vis2"
out_dir.mkdir(exist_ok=True)
for name, cfg in CANDS.items():
    for i in range(5):
        enhance(FRAMES[i], **cfg)
    samples = []
    sizes = []
    for _ in range(5):
        for f in FRAMES:
            t0 = time.perf_counter()
            out = enhance(f, **cfg)
            samples.append((time.perf_counter() - t0) * 1000.0)
            sizes.append(len(out))
    s = sorted(samples)
    p95 = s[int(round(0.95 * (len(s) - 1)))]
    ms = []
    for f in FRAMES[::10]:
        img = cv2.imdecode(np.frombuffer(enhance(f, **cfg), np.uint8), cv2.IMREAD_COLOR)
        ms.append(metrics(img))
    print(
        f"{name:28s} mean={statistics.fmean(s):5.2f} p95={p95:5.2f} max={s[-1]:5.2f} ms bytes={statistics.fmean(sizes):5.0f} "
        f"lapvar={statistics.fmean(m['lapvar'] for m in ms):6.1f} ten={statistics.fmean(m['ten'] for m in ms):5.2f} std={statistics.fmean(m['std'] for m in ms):5.1f} ent={statistics.fmean(m['ent'] for m in ms):5.2f}"
    )
    (out_dir / f"{name.split('_')[0]}.jpg").write_bytes(enhance(FRAMES[40], **cfg))

(BENCH / "vis2" / "raw.jpg").write_bytes(FRAMES[40])
print("written")
