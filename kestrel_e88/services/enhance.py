"""Real-time enhancement for the optional display stream.

The raw drone JPEG is never modified: it stays available untouched on
``/mjpeg`` for fallback and for judging obstacles and distances. This module
builds the second, cleaner display stream served on ``/mjpeg/enhanced``:

    JPEG decode -> LAB split -> non-local means luma denoise
    -> motion-adaptive temporal blend with the previous frame (averages
       residual grain where the scene is still, updates immediately where it
       moves) -> optional CLAHE -> high-threshold edge unsharp mask (sharpens
       real edges only) -> gentle global contrast -> chroma Gaussian cleanup
    -> optional chroma gain + second edge pass + upscaling -> JPEG encode

Earlier designs (Gaussian base/detail coring, bilateral + CLAHE) barely
changed live temporal wall noise and either amplified grain or flattened wood
slats. Multi-frame live captures showed non-local means plus the motion-gated
temporal blend roughly halves flat-wall grain (temporal and spatial) while the
thresholded edge pass keeps wood slats and frame edges crisp.

At the E88's native 640x480 / ~22 fps this costs roughly 14-15 ms per frame on
the development host, leaving room inside the 40-45 ms frame interval.
Processing runs on a dedicated worker thread with a single-frame latest-only
buffer (see ``VideoPipeline``), so slow frames are skipped rather than queued
and the display stays fresh.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque

import cv2
import numpy as np
import simplejpeg

from kestrel_e88.config import EnhancementSettings

# Non-local means parameters for the default luma denoise. On a 640x480 frame a
# 7-pixel search window is ~6x faster than OpenCV's 21-pixel default (10 ms vs
# 60 ms) and was visually near-identical after the temporal blend.
NLM_TEMPLATE_WINDOW = 7
NLM_SEARCH_WINDOW = 7
# Motion-adaptive temporal blend thresholds (luma levels): differences below
# LOW are treated as static (full temporal blend), above HIGH as motion (no
# blend), linear in between.
TEMPORAL_LOW_THRESHOLD = 2.0
TEMPORAL_HIGH_THRESHOLD = 10.0
# Reset temporal history after a pause longer than this (e.g. nobody watched
# the enhanced stream for a few frames) so a stale frame is never blended in.
# Normal E88 frames arrive every ~45 ms, so 0.2 s only trips on real pauses.
TEMPORAL_MAX_GAP_S = 0.2
# Fixed fine-detail radius for the optional second sharpening stage.
EDGE_RADIUS = 0.6
# Bilateral filter parameters for the optional edge-preserving base layer
# (denoise="bilateral").
BILATERAL_D = 7
BILATERAL_SIGMA_COLOR = 25.0
BILATERAL_SIGMA_SPACE = 7.0
# LAB neutral point used for chroma gain and contrast expansion.
_LAB_NEUTRAL = 128.0


class PerformanceMonitor:
    """Rolling processing-time statistics for the enhancement worker.

    Tracks the last ``window`` processing durations (milliseconds) and the
    interval between completed frames so callers can check the real budget
    instead of guessing. Thread-safe: the worker records, the API reads.
    """

    # A gap between consecutive completions wider than this is idle time, not
    # slow processing (the pipeline times out frames after 2 s).
    _IDLE_GAP_S = 2.0

    def __init__(self, window: int = 100) -> None:
        self._lock = threading.Lock()
        self._samples_ms: deque[float] = deque(maxlen=window)
        self._done_times: deque[float] = deque(maxlen=window)
        self._last_done_ts: float | None = None

    def record(self, start: float, end: float) -> None:
        duration_ms = (end - start) * 1000.0
        with self._lock:
            self._samples_ms.append(duration_ms)
            self._done_times.append(end)
            self._last_done_ts = end

    def stats(self) -> dict[str, float | int]:
        with self._lock:
            values = sorted(self._samples_ms)
            times = list(self._done_times)
        count = len(values)
        if count == 0:
            return {
                "processing_ms": 0.0,
                "p95_ms": 0.0,
                "processing_fps": 0.0,
                "samples": 0,
            }
        fps = 0.0
        # Measure throughput over the current contiguous processing burst only:
        # idle pauses between enhanced viewers must not dilute the rate while a
        # viewer is actually connected. Slow frames beyond the timeout are
        # already dropped/fallen back, so any gap wider than that is idle time.
        burst_start = len(times) - 1
        while burst_start > 0 and (
            times[burst_start] - times[burst_start - 1] <= self._IDLE_GAP_S
        ):
            burst_start -= 1
        burst = times[burst_start:]
        if len(burst) >= 2 and burst[-1] > burst[0]:
            fps = (len(burst) - 1) / (burst[-1] - burst[0])
        p95_index = min(count - 1, max(0, math.ceil(0.95 * count) - 1))
        return {
            "processing_ms": round(sum(values) / count, 2),
            "p95_ms": round(values[p95_index], 2),
            "processing_fps": round(fps, 1),
            "samples": count,
        }


def _unsharp_mask(luma: np.ndarray, radius: float, amount: float, threshold: int) -> np.ndarray:
    """Classic unsharp mask on one 8-bit luma plane.

    Used directly when ``denoise="none"`` and for the optional fine-detail
    stage. ``threshold`` gates the sharpened signal: pixels whose difference
    from the original is below it keep the original value, so flat areas are
    not amplified into grain or halos.
    """
    blurred = cv2.GaussianBlur(luma, (0, 0), radius)
    sharpened = cv2.addWeighted(luma, 1.0 + amount, blurred, -amount, 0)
    if threshold <= 0:
        return sharpened
    mask = cv2.absdiff(sharpened, luma) >= threshold
    return np.where(mask, sharpened, luma).astype(np.uint8)  # type: ignore[return-value]


def _split_detail(
    luma: np.ndarray, base: np.ndarray, amount: float, threshold: int
) -> tuple[np.ndarray, np.ndarray]:
    """Split luma into a float base and a soft-cored, boosted detail layer.

    Detail below ``threshold / 2`` luma levels is removed (sensor/JPEG grain),
    detail above ``1.5 * threshold`` is kept fully, with a linear ramp between
    so textures fade in smoothly. ``amount`` is the unsharp-mask strength:
    the cored detail is multiplied by ``1 + amount``.
    """
    base_f = base.astype(np.float32)
    detail = luma.astype(np.float32) - base_f
    if threshold > 0:
        low = threshold * 0.5
        high = threshold * 1.5
        gate = np.clip((np.abs(detail) - low) / (high - low), 0.0, 1.0)
        detail = detail * gate
    if amount > 0:
        detail = detail * (1.0 + amount)
    return base_f, detail


def _edge_sharpen(luma_f: np.ndarray, radius: float, amount: float, threshold: int) -> np.ndarray:
    """Boost only detail that clears the noise gate on a float luma plane.

    ``luma + detail * gate * amount`` leaves flat/noisy areas untouched while
    restoring crispness to edges and textured structures after denoising.
    """
    if amount <= 0:
        return luma_f
    base = cv2.GaussianBlur(luma_f, (0, 0), radius)
    detail = luma_f - base
    if threshold > 0:
        low = threshold * 0.5
        high = threshold * 1.5
        gate = np.clip((np.abs(detail) - low) / (high - low), 0.0, 1.0)
        detail = detail * gate
    return luma_f + detail * amount


class FrameEnhancer:
    """JPEG-to-JPEG enhancement chain; used from one worker thread at a time."""

    def __init__(self, settings: EnhancementSettings | None = None) -> None:
        self.settings = settings or EnhancementSettings()
        s = self.settings
        self._clahe: cv2.CLAHE | None = (
            cv2.createCLAHE(clipLimit=s.clahe_clip, tileGridSize=(8, 8))
            if s.clahe_clip > 0
            else None
        )
        self._chroma_lut: np.ndarray | None = None
        if s.color_gain != 1.0:
            levels = np.arange(256, dtype=np.float32)
            boosted = (levels - _LAB_NEUTRAL) * s.color_gain + _LAB_NEUTRAL
            self._chroma_lut = np.clip(boosted, 0, 255).astype(np.uint8)
        if s.opencv_threads > 0:
            cv2.setNumThreads(s.opencv_threads)
        self._prev_luma: np.ndarray | None = None
        self._prev_ts = 0.0
        self._stage_lock = threading.Lock()
        self._stage_ms: dict[str, float] = {
            "decode": 0.0,
            "denoise": 0.0,
            "sharpen": 0.0,
            "color": 0.0,
            "encode": 0.0,
            "total": 0.0,
        }

    def stage_timings(self) -> dict[str, float]:
        """Return the most recent per-stage processing times in milliseconds."""
        with self._stage_lock:
            return dict(self._stage_ms)

    def _record_stages(self, **stages: float) -> None:
        with self._stage_lock:
            for name, value in stages.items():
                self._stage_ms[name] = round(value * 1000.0, 2)

    def reset(self) -> None:
        """Drop temporal history (e.g. before processing an unrelated frame)."""
        self._prev_luma = None
        self._prev_ts = 0.0

    def _temporal_blend(self, current: np.ndarray, now: float, alpha: float) -> np.ndarray:
        """Motion-adaptive blend of denoised luma with the previous output."""
        previous = self._prev_luma
        if alpha <= 0 or previous is None or previous.shape != current.shape:
            self._prev_luma = current
            self._prev_ts = now
            return current
        diff = np.abs(current - previous)
        span = TEMPORAL_HIGH_THRESHOLD - TEMPORAL_LOW_THRESHOLD
        trust = np.clip((TEMPORAL_HIGH_THRESHOLD - diff) / span, 0.0, 1.0)
        weight = alpha * trust
        blended = previous * weight + current * (1.0 - weight)
        self._prev_luma = blended
        self._prev_ts = now
        return blended

    def enhance_jpeg(self, data: bytes) -> bytes:
        """Return an enhanced JPEG for ``data``; raises on undecodable input."""
        s = self.settings
        now = time.monotonic()
        if self._prev_luma is not None and now - self._prev_ts > TEMPORAL_MAX_GAP_S:
            self._prev_luma = None

        t0 = time.perf_counter()
        # Accurate libjpeg-turbo decode: ~0.3 ms for a 640x480 E88 frame.
        bgr = simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=False, fastupsample=True)
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        luma_u8, a_ch, b_ch = cv2.split(lab)
        t_decode = time.perf_counter()

        if s.denoise == "nlmeans":
            # 1. Non-local means luma denoise: averages similar patches so
            # flat-wall grain drops while edges/texture survive.
            if s.nlmeans_h > 0:
                luma_f = cv2.fastNlMeansDenoising(
                    luma_u8, None, s.nlmeans_h, NLM_TEMPLATE_WINDOW, NLM_SEARCH_WINDOW
                ).astype(np.float32)
            else:
                luma_f = luma_u8.astype(np.float32)

            # 2. Motion-adaptive temporal blend: static pixels average with
            # the previous output (cuts residual grain further); pixels that
            # moved are taken from the current frame only.
            luma_f = self._temporal_blend(luma_f, now, s.temporal_alpha)

            # 3. Optional CLAHE on the denoised luma (off by default).
            if self._clahe is not None:
                luma_u8 = self._clahe.apply(np.clip(luma_f + 0.5, 0, 255).astype(np.uint8))
                luma_f = luma_u8.astype(np.float32)
            t_denoise = time.perf_counter()

            # 4. High-threshold edge sharpening restores crispness without
            # lifting the smoothed grain floor.
            luma_f = _edge_sharpen(luma_f, s.usm_radius, s.usm_amount, s.usm_threshold)
            t_sharpen = time.perf_counter()
        elif s.denoise in ("gaussian", "bilateral"):
            self._prev_luma = None
            # 1. Smooth base layer: noise in flat areas is averaged out while
            # strong edges stay in the detail layer.
            if s.denoise == "gaussian":
                base = cv2.GaussianBlur(luma_u8, (0, 0), s.usm_radius)
            else:
                base = cv2.bilateralFilter(
                    luma_u8, BILATERAL_D, BILATERAL_SIGMA_COLOR, BILATERAL_SIGMA_SPACE
                )

            # 2. Noise-cored unsharp mask: drop tiny detail (grain), boost the
            # rest, then recombine with the base.
            base_f, detail = _split_detail(luma_u8, base, s.usm_amount, s.usm_threshold)

            # 3. Optional CLAHE local contrast, applied to the smooth base only
            # so it cannot amplify the cored-out grain (off by default).
            if self._clahe is not None:
                base_f = self._clahe.apply(base).astype(np.float32)

            luma_f = base_f + detail
            t_denoise = time.perf_counter()
            t_sharpen = t_denoise
        else:
            self._prev_luma = None
            # Classic path without base/detail denoising (explicit opt-in).
            luma = luma_u8
            if self._clahe is not None:
                luma = self._clahe.apply(luma)
            t_denoise = time.perf_counter()
            if s.usm_amount > 0:
                luma = _unsharp_mask(luma, s.usm_radius, s.usm_amount, s.usm_threshold)
            luma_f = luma.astype(np.float32)
            t_sharpen = time.perf_counter()

        # 5. Gentle global contrast around the LAB neutral point (1.03).
        if s.contrast_gain != 1.0:
            luma_f = _LAB_NEUTRAL + (luma_f - _LAB_NEUTRAL) * s.contrast_gain

        luma = np.clip(luma_f + 0.5, 0, 255).astype(np.uint8)

        # 6. Optional second, finer edge-enhancement stage (off by default).
        if s.edge_amount > 0:
            luma = _unsharp_mask(luma, EDGE_RADIUS, s.edge_amount, 0)

        # 7. Chroma noise cleanup (Gaussian on a/b only), then optional gain.
        if s.chroma_sigma > 0:
            a_ch = cv2.GaussianBlur(a_ch, (0, 0), s.chroma_sigma)
            b_ch = cv2.GaussianBlur(b_ch, (0, 0), s.chroma_sigma)
        if self._chroma_lut is not None:
            a_ch = cv2.LUT(a_ch, self._chroma_lut)
            b_ch = cv2.LUT(b_ch, self._chroma_lut)

        out = cv2.cvtColor(cv2.merge([luma, a_ch, b_ch]), cv2.COLOR_LAB2BGR)

        # 8. Optional upscaling (off by default: scale == 1.0).
        if s.scale > 1.0:
            out = cv2.resize(out, None, fx=s.scale, fy=s.scale, interpolation=cv2.INTER_CUBIC)
        t_color = time.perf_counter()

        # 9. Accurate JPEG encode; 4:2:0 matches the drone's own chroma layout.
        encoded = simplejpeg.encode_jpeg(
            out,
            quality=s.quality,
            colorspace="BGR",
            colorsubsampling="420",
            fastdct=False,
        )
        t_encode = time.perf_counter()
        self._record_stages(
            decode=t_decode - t0,
            denoise=t_denoise - t_decode,
            sharpen=t_sharpen - t_denoise,
            color=t_color - t_sharpen,
            encode=t_encode - t_color,
            total=t_encode - t0,
        )
        return encoded
