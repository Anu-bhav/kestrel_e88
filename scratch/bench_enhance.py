"""Benchmark candidate enhancement chains on real 640x480 E88 frames."""
from __future__ import annotations

import statistics
import time
from pathlib import Path

import cv2
import numpy as np
import simplejpeg

BENCH = Path("/tmp/kestrel_bench")
RAW = (BENCH / "stream.bin").read_bytes()


def extract_frames(raw: bytes) -> list[bytes]:
    parts = raw.split(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n")
    frames = []
    for p in parts[1:]:
        end = p.find(b"\r\n--frame")
        if end == -1:
            end = p.rfind(b"\r\n")
        data = p[:end] if end != -1 else p.rstrip(b"\r\n")
        if data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9":
            frames.append(data)
    return frames


FRAMES = extract_frames(RAW)
print(f"frames={len(FRAMES)} dims={cv2.imdecode(np.frombuffer(FRAMES[0], np.uint8), cv2.IMREAD_COLOR).shape}")

DECODED = [cv2.imdecode(np.frombuffer(f, np.uint8), cv2.IMREAD_COLOR) for f in FRAMES]


def stats(samples_ms: list[float]) -> dict[str, float]:
    s = sorted(samples_ms)
    n = len(s)

    def pct(p: float) -> float:
        return s[min(n - 1, max(0, int(round(p * (n - 1)))))]

    return {
        "mean": round(statistics.fmean(s), 3),
        "p50": round(stats_median(s), 3),
        "p95": round(pct(0.95), 3),
        "p99": round(pct(0.99), 3),
        "max": round(s[-1], 3),
    }


def stats_median(s: list[float]) -> float:
    return statistics.median(s)


def bench(label: str, fn, loops: int = 5, warmup: int = 10) -> list[float]:
    for i in range(warmup):
        fn(DECODED[i % len(DECODED)])
    samples: list[float] = []
    for _ in range(loops):
        for img in DECODED:
            t0 = time.perf_counter()
            fn(img)
            samples.append((time.perf_counter() - t0) * 1000.0)
    st = stats(samples)
    print(f"{label:58s} mean={st['mean']:6.2f} p50={st['p50']:6.2f} p95={st['p95']:6.2f} p99={st['p99']:6.2f} max={st['max']:6.2f} ms")
    return samples


# ---------------------------------------------------------------- decode
def dec_cv2(data: bytes):
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


def dec_sj_rgb(data: bytes):
    return simplejpeg.decode_jpeg(data, colorspace="RGB")


def dec_sj_bgr(data: bytes):
    return simplejpeg.decode_jpeg(data, colorspace="BGR")


def dec_sj_bgr_fast(data: bytes):
    return simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=True, fastupsample=True)


print("\n== decode (89 frames x 5 loops, ms/frame) ==")
for threads in (None, 1):
    if threads is not None:
        cv2.setNumThreads(threads)
        print(f"-- cv2.setNumThreads({threads}) --")
    for name, fn in [
        ("cv2.imdecode", dec_cv2),
        ("simplejpeg RGB", dec_sj_rgb),
        ("simplejpeg BGR", dec_sj_bgr),
        ("simplejpeg BGR fastdct+fastup", dec_sj_bgr_fast),
        ("validate only: is_valid_jpeg-ish simplejpeg RGB", lambda d: simplejpeg.decode_jpeg(d, colorspace="RGB")),
    ]:
        samples = []
        for _ in range(5):
            for f in FRAMES:
                t0 = time.perf_counter()
                fn(f)
                samples.append((time.perf_counter() - t0) * 1000.0)
        st = stats(samples)
        print(f"{name:58s} mean={st['mean']:6.2f} p50={st['p50']:6.2f} p95={st['p95']:6.2f} ms")

cv2.setNumThreads(1)
print("-- cv2.setNumThreads(1) for the rest --")

# ---------------------------------------------------------------- stages
gray = [cv2.cvtColor(i, cv2.COLOR_BGR2GRAY) for i in DECODED[:10]]


def stage(label, fn, frames):
    samples = []
    for _ in range(5):
        for img in frames:
            t0 = time.perf_counter()
            fn(img)
            samples.append((time.perf_counter() - t0) * 1000.0)
    st = stats(samples)
    print(f"{label:58s} mean={st['mean']:6.2f} p50={st['p50']:6.2f} p95={st['p95']:6.2f} max={st['max']:6.2f} ms")


print("\n== individual stages (ms/op) ==")
stage("gaussian blur BGR sigma 0.6 k5", lambda i: cv2.GaussianBlur(i, (0, 0), 0.6), DECODED[:20])
stage("gaussian blur BGR sigma 0.8 k5", lambda i: cv2.GaussianBlur(i, (0, 0), 0.8), DECODED[:20])
stage("gaussian blur BGR sigma 1.0 k5", lambda i: cv2.GaussianBlur(i, (0, 0), 1.0), DECODED[:20])
stage("bilateral d=5 sc=25 ss=5", lambda i: cv2.bilateralFilter(i, 5, 25, 5), DECODED[:20])
stage("bilateral d=5 sc=35 ss=7", lambda i: cv2.bilateralFilter(i, 5, 35, 7), DECODED[:20])
stage("bilateral d=7 sc=35 ss=7", lambda i: cv2.bilateralFilter(i, 7, 35, 7), DECODED[:20])
stage("fastNlMeansDenoisingColored h=3", lambda i: cv2.fastNlMeansDenoisingColored(i, None, 3, 3, 7, 21), DECODED[:5])
stage("cvtColor BGR2LAB", lambda i: cv2.cvtColor(i, cv2.COLOR_BGR2LAB), DECODED[:20])
stage("cvtColor LAB2BGR", lambda i: cv2.cvtColor(i, cv2.COLOR_LAB2BGR), DECODED[:20])
clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
stage("CLAHE clip2.0 8x8 on gray", lambda g: clahe.apply(g), gray)
clahe3 = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
stage("CLAHE clip3.0 8x8 on gray", lambda g: clahe3.apply(g), gray)
stage("USM BGR r1.0 a0.6 thr0", lambda i: cv2.addWeighted(i, 1.6, cv2.GaussianBlur(i, (0, 0), 1.0), -0.6, 0), DECODED[:20])
stage("USM gray r1.0 a0.6 thr0", lambda g: cv2.addWeighted(g, 1.6, cv2.GaussianBlur(g, (0, 0), 1.0), -0.6, 0), gray)
stage("USM gray r1.2 a0.8 thr0 (via LUT/absdiff?)", lambda g: cv2.addWeighted(g, 1.8, cv2.GaussianBlur(g, (0, 0), 1.2), -0.8, 0), gray)
stage("Laplacian gray k3", lambda g: cv2.Laplacian(g, cv2.CV_16S, ksize=3), gray)
stage("Sobel gray dx+dy magnitude", lambda g: cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1)), gray[:5])
stage("HSV saturation 1.08", lambda i: cv2.cvtColor(cv2.cvtColor(i, cv2.COLOR_BGR2HSV).astype(np.float32) * np.array([1, 1.08, 1], np.float32), cv2.COLOR_HSV2BGR), DECODED[:20])
stage("upscale 1.5x cubic", lambda i: cv2.resize(i, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC), DECODED[:20])
stage("upscale 1.5x lanczos4", lambda i: cv2.resize(i, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_LANCZOS4), DECODED[:20])
stage("upscale 2.0x cubic", lambda i: cv2.resize(i, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC), DECODED[:20])

print("\n== encode (ms/frame, avg output bytes) ==")
for label, fn in [
    ("cv2 imencode q80", lambda i: cv2.imencode(".jpg", i, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()),
    ("cv2 imencode q82", lambda i: cv2.imencode(".jpg", i, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes()),
    ("cv2 imencode q85", lambda i: cv2.imencode(".jpg", i, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()),
    ("simplejpeg q80 420", lambda i: simplejpeg.encode_jpeg(i, quality=80, colorspace="BGR", colorsubsampling="420")),
    ("simplejpeg q82 420", lambda i: simplejpeg.encode_jpeg(i, quality=82, colorspace="BGR", colorsubsampling="420")),
    ("simplejpeg q85 420", lambda i: simplejpeg.encode_jpeg(i, quality=85, colorspace="BGR", colorsubsampling="420")),
    ("simplejpeg q85 420 fastdct", lambda i: simplejpeg.encode_jpeg(i, quality=85, colorspace="BGR", colorsubsampling="420", fastdct=True)),
    ("simplejpeg q85 422", lambda i: simplejpeg.encode_jpeg(i, quality=85, colorspace="BGR", colorsubsampling="422")),
]:
    samples = []
    out = None
    for _ in range(5):
        for img in DECODED:
            t0 = time.perf_counter()
            out = fn(img)
            samples.append((time.perf_counter() - t0) * 1000.0)
    st = stats(samples)
    print(f"{label:58s} mean={st['mean']:6.2f} p50={st['p50']:6.2f} p95={st['p95']:6.2f} ms  bytes={len(out)}")

RAW_BYTES = statistics.fmean(len(f) for f in FRAMES)
print(f"\nraw JPEG avg bytes = {RAW_BYTES:.0f}")


# ---------------------------------------------------------------- pipelines
def enhance_core(
    bgr: np.ndarray,
    *,
    denoise: str = "gauss",
    denoise_sigma: float = 0.6,
    bilateral_sc: int = 25,
    clip: float = 2.0,
    tiles: int = 8,
    usm_radius: float = 1.0,
    usm_amount: float = 0.6,
    usm_threshold: int = 2,
    usm2_radius: float = 0.0,
    usm2_amount: float = 0.0,
    saturation: float = 1.0,
    debug: dict | None = None,
) -> np.ndarray:
    t = [time.perf_counter()]
    if denoise == "bilateral":
        work = cv2.bilateralFilter(bgr, 5, bilateral_sc, 5)
    else:
        work = bgr
    t.append(time.perf_counter())
    lab = cv2.cvtColor(work, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    t.append(time.perf_counter())
    if denoise == "gauss":
        l_ch = cv2.GaussianBlur(l_ch, (0, 0), denoise_sigma)
    t.append(time.perf_counter())
    if clip > 0:
        clahe = cv2.createCLAHE(clipLimit=clip, tileGridSize=(tiles, tiles))
        l_ch = clahe.apply(l_ch)
    t.append(time.perf_counter())
    if usm_amount > 0:
        blur = cv2.GaussianBlur(l_ch, (0, 0), usm_radius)
        sharp = cv2.addWeighted(l_ch, 1.0 + usm_amount, blur, -usm_amount, 0)
        if usm_threshold > 0:
            diff = cv2.absdiff(sharp, l_ch)
            mask = cv2.compare(diff, usm_threshold, cv2.CMP_GE)  # 255 where diff >= thr
            l_ch = np.where(mask > 0, sharp, l_ch)
        else:
            l_ch = sharp
    t.append(time.perf_counter())
    if usm2_amount > 0 and usm2_radius > 0:
        blur2 = cv2.GaussianBlur(l_ch, (0, 0), usm2_radius)
        sharp2 = cv2.addWeighted(l_ch, 1.0 + usm2_amount, blur2, -usm2_amount, 0)
        l_ch = sharp2
    t.append(time.perf_counter())
    if saturation != 1.0:
        hsv = cv2.cvtColor(work, cv2.COLOR_BGR2HSV).astype(np.float32)
        hsv[:, :, 1] = np.clip(hsv[:, :, 1] * saturation, 0, 255)
        work = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
        lab = cv2.cvtColor(work, cv2.COLOR_BGR2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
    out = cv2.cvtColor(cv2.merge([l_ch, a_ch, b_ch]), cv2.COLOR_LAB2BGR)
    t.append(time.perf_counter())
    if debug is not None:
        debug["stages"] = [round((t[i + 1] - t[i]) * 1000, 3) for i in range(len(t) - 1)]
    return out


def metrics(img: np.ndarray) -> dict[str, float]:
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    lap = cv2.Laplacian(g, cv2.CV_64F)
    gx = cv2.Sobel(g, cv2.CV_64F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_64F, 0, 1, ksize=3)
    ten = float(np.mean(np.sqrt(gx * gx + gy * gy)))
    hist = cv2.calcHist([g], [0], None, [256], [0, 256]).ravel()
    p = hist / hist.sum()
    p = p[p > 0]
    ent = float(-(p * np.log2(p)).sum())
    return {
        "lapvar": round(float(lap.var()), 1),
        "tenengrad": round(ten, 2),
        "gray_std": round(float(g.std()), 2),
        "entropy": round(ent, 2),
    }


def pipeline_fn(
    *,
    decode: str = "cv2",
    encode: str = "cv2",
    quality: int = 85,
    scale: float = 1.0,
    **kw,
):
    def run(data: bytes):
        if decode == "cv2":
            img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        elif decode == "sj":
            img = simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=True, fastupsample=True)
        else:
            raise ValueError(decode)
        out = enhance_core(img, **kw)
        if scale != 1.0:
            out = cv2.resize(out, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        if encode == "cv2":
            ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, quality])
            assert ok
            return buf.tobytes()
        if encode == "sj":
            return simplejpeg.encode_jpeg(out, quality=quality, colorspace="BGR", colorsubsampling="420", fastdct=True)
        raise ValueError(encode)

    return run


CONFIGS = [
    ("baseline: decode cv2 + encode cv2 q85 (no enhance)", dict(denoise="none", clip=0, usm_amount=0)),
    ("light: gaussL0.6 + CLAHE2.0 + USM r1.0 a0.5 thr2", dict(denoise="gauss", denoise_sigma=0.6, clip=2.0, usm_radius=1.0, usm_amount=0.5, usm_threshold=2)),
    ("light-sj: same, simplejpeg decode+encode q85", dict(decode="sj", encode="sj", denoise="gauss", denoise_sigma=0.6, clip=2.0, usm_radius=1.0, usm_amount=0.5, usm_threshold=2)),
    ("balanced: gaussL0.6 + CLAHE2.2 + USM r1.0 a0.65 thr2", dict(denoise="gauss", denoise_sigma=0.6, clip=2.2, usm_radius=1.0, usm_amount=0.65, usm_threshold=2)),
    ("balanced-2stage: + USM r0.5 a0.25", dict(denoise="gauss", denoise_sigma=0.6, clip=2.2, usm_radius=1.0, usm_amount=0.65, usm_threshold=2, usm2_radius=0.5, usm2_amount=0.25)),
    ("bilateral: bilat(5,25,5) + CLAHE2.0 + USM r1.0 a0.6 thr2", dict(denoise="bilateral", clip=2.0, usm_radius=1.0, usm_amount=0.6, usm_threshold=2)),
    ("bilateral-strong: bilat(5,35,5) + CLAHE2.5 + USM r1.2 a0.8", dict(denoise="bilateral", bilateral_sc=35, clip=2.5, usm_radius=1.2, usm_amount=0.8, usm_threshold=2)),
    ("strong: gaussL0.8 + CLAHE3.0 + USM r1.2 a0.9 + sat1.08", dict(denoise="gauss", denoise_sigma=0.8, clip=3.0, usm_radius=1.2, usm_amount=0.9, usm_threshold=2, saturation=1.08)),
    ("nlmeans: nlm(3) + CLAHE2.0 + USM r1.0 a0.6", dict(denoise="none", clip=2.0, usm_radius=1.0, usm_amount=0.6, usm_threshold=2)),
    ("balanced + upscale 1.5x cubic q85", dict(denoise="gauss", denoise_sigma=0.6, clip=2.2, usm_radius=1.0, usm_amount=0.65, usm_threshold=2, scale=1.5)),
    ("balanced + upscale 2x cubic q85", dict(denoise="gauss", denoise_sigma=0.6, clip=2.2, usm_radius=1.0, usm_amount=0.65, usm_threshold=2, scale=2.0)),
]


def eval_config(label: str, cfg: dict) -> None:
    fn = pipeline_fn(**cfg)
    for i in range(5):
        fn(FRAMES[i])
    samples = []
    sizes = []
    outputs = []
    for _ in range(5):
        for data in FRAMES:
            t0 = time.perf_counter()
            out = fn(data)
            samples.append((time.perf_counter() - t0) * 1000.0)
            sizes.append(len(out))
    outputs = [fn(d) for d in FRAMES]
    st = stats(samples)
    # metrics on frame 0
    img_out = cv2.imdecode(np.frombuffer(outputs[0], np.uint8), cv2.IMREAD_COLOR)
    m_out = metrics(img_out)
    m_raw = metrics(DECODED[0])
    print(
        f"{label:62s} mean={st['mean']:6.2f} p50={st['p50']:6.2f} p95={st['p95']:6.2f} p99={st['p99']:6.2f} max={st['max']:6.2f} "
        f"fps_cap={1000.0 / st['p95']:5.1f} bytes={statistics.fmean(sizes):6.0f} "
        f"lapvar={m_out['lapvar']:6.1f} (raw {m_raw['lapvar']:5.1f}) ten={m_out['tenengrad']:5.2f} std={m_out['gray_std']:5.1f} ent={m_out['entropy']:4.2f}"
    )
    return outputs


print("\n== end-to-end candidate pipelines (decode+enhance+encode over 89 frames x 5) ==")
print(f"raw metrics: {metrics(DECODED[0])}")
results = {}
for label, cfg in CONFIGS:
    if label.startswith("nlmeans"):
        continue
    results[label] = eval_config(label, cfg)

# nlmeans separately (slow)
def nlmeans_run(data: bytes):
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    img = cv2.fastNlMeansDenoisingColored(img, None, 3, 3, 7, 21)
    out = enhance_core(img, denoise="none", clip=2.0, usm_radius=1.0, usm_amount=0.6, usm_threshold=2)
    ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes()


samples = []
for _ in range(2):
    for data in FRAMES[:10]:
        t0 = time.perf_counter()
        nlmeans_run(data)
        samples.append((time.perf_counter() - t0) * 1000.0)
st = stats(samples)
print(f"{'nlmeans: NLM colored(3) + CLAHE2.0 + USM a0.6 + q85':62s} mean={st['mean']:6.2f} p50={st['p50']:6.2f} p95={st['p95']:6.2f} ms (first 10 frames x2)")

# save visuals for the chosen candidates
print("\n== saving comparison visuals ==")
names = [
    ("light", "light: gaussL0.6 + CLAHE2.0 + USM r1.0 a0.5 thr2"),
    ("balanced", "balanced: gaussL0.6 + CLAHE2.2 + USM r1.0 a0.65 thr2"),
    ("balanced2", "balanced-2stage: + USM r0.5 a0.25"),
    ("bilateral", "bilateral: bilat(5,25,5) + CLAHE2.0 + USM r1.0 a0.6 thr2"),
    ("strong", "strong: gaussL0.8 + CLAHE3.0 + USM r1.2 a0.9 + sat1.08"),
]
(BENCH / "vis").mkdir(exist_ok=True)
(BENCH / "vis" / "raw.jpg").write_bytes(FRAMES[40])
for short, label in names:
    if label in results:
        (BENCH / "vis" / f"{short}.jpg").write_bytes(results[label][40])
print("saved", sorted(p.name for p in (BENCH / "vis").iterdir()))
