"""Round 3: chosen config (A) — OpenCV thread count and higher-resolution headroom."""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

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


FRAMES = extract_frames((BENCH / "stream.bin").read_bytes())[::2]  # 45 frames


def enhance(data: bytes, clahe_state: list, **kw) -> bytes:
    bgr = simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=True, fastupsample=True)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    l_ch = cv2.bilateralFilter(l_ch, 5, 25, 5)
    l_ch = clahe_state[0].apply(l_ch)
    blur = cv2.GaussianBlur(l_ch, (0, 0), 1.0)
    sharp = cv2.addWeighted(l_ch, 1.55, blur, -0.55, 0)
    mask = cv2.compare(cv2.absdiff(sharp, l_ch), 2, cv2.CMP_GE)
    l_ch = np.where(mask > 0, sharp, l_ch).astype(np.uint8)
    out = cv2.cvtColor(cv2.merge([l_ch, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    return simplejpeg.encode_jpeg(
        out, quality=82, colorspace="BGR", colorsubsampling="420", fastdct=True
    )


def run(label: str, frames: list[bytes], threads: int | None) -> None:
    if threads is not None:
        cv2.setNumThreads(threads)
    clahe = [cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))]
    for i in range(5):
        enhance(frames[i % len(frames)], clahe)
    samples = []
    t_start = time.perf_counter()
    for _ in range(4):
        for f in frames:
            t0 = time.perf_counter()
            enhance(f, clahe)
            samples.append((time.perf_counter() - t0) * 1000.0)
    s = sorted(samples)
    p95 = s[int(round(0.95 * (len(s) - 1)))]
    print(
        f"{label:44s} threads={cv2.getNumThreads():2d} n={len(s):3d} mean={statistics.fmean(s):5.2f} p50={statistics.median(s):5.2f} p95={p95:5.2f} p99={s[int(round(0.99 * (len(s) - 1)))]:5.2f} max={s[-1]:5.2f} ms"
    )


for t in (None, 1, 2, 4):
    run("640x480 real frames", FRAMES, t)

# synthetic 0.8 MP / 720p variants of the real frames (same content, larger pixel count)
for w, h, name in ((1024, 768, "1024x768 ~0.8MP"), (1280, 720, "1280x720 720p")):
    big = []
    for f in FRAMES[:15]:
        img = cv2.imdecode(np.frombuffer(f, np.uint8), cv2.IMREAD_COLOR)
        up = cv2.resize(img, (w, h), interpolation=cv2.INTER_CUBIC)
        ok, buf = cv2.imencode(".jpg", up, [cv2.IMWRITE_JPEG_QUALITY, 82])
        big.append(buf.tobytes())
    for t in (None, 1):
        run(name, big, t)
