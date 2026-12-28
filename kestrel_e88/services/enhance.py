"""Real-time enhancement for the optional display stream.

The raw drone JPEG is never modified: it stays available untouched on
``/mjpeg`` for fallback and for judging obstacles and distances. This module
builds the second, cleaner display stream served on ``/mjpeg/enhanced``:

    JPEG decode -> LAB split -> smooth luma base + detail layer
    -> soft noise coring of the detail layer (kills sensor/JPEG grain while
       keeping real texture) -> optional CLAHE on the base layer (off by
       default) -> detail boost (noise-cored unsharp mask) -> optional
       second-stage edge pass -> gentle global contrast
    -> optional chroma gain + chroma noise smoothing -> optional upscaling
       (off by default) -> JPEG encode

The first design used bilateral denoise + CLAHE clip 2.0 + USM 0.55/threshold
2. Multi-frame live captures showed that combination amplified flat-wall grain
by ~2.5x and added halos, so the defaults now avoid global histogram
equalisation and only sharpen detail that clears the noise floor.

At the E88's native 640x480 / ~22 fps this costs roughly 3-4 ms per frame on
the development host, leaving plenty of headroom inside the 40-45 ms frame
interval. Processing runs on a dedicated worker thread with a single-frame
latest-only buffer (see ``VideoPipeline``), so slow frames are skipped rather
than queued and the display stays fresh.
"""

from __future__ import annotations

import math
import threading
from collections import deque

import cv2
import numpy as np
import simplejpeg

from kestrel_e88.config import EnhancementSettings

# Fixed fine-detail radius for the optional second sharpening stage.
EDGE_RADIUS = 0.6
# Bilateral filter parameters for the optional edge-preserving base layer
# (denoise="bilateral"); the default Gaussian base is faster and tested cleaner.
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

    def __init__(self, window: int = 100) -> None:
        self._lock = threading.Lock()
        self._samples_ms: deque[float] = deque(maxlen=window)
        self._last_done_ts: float | None = None
        self._fps = 0.0

    def record(self, start: float, end: float) -> None:
        duration_ms = (end - start) * 1000.0
        with self._lock:
            self._samples_ms.append(duration_ms)
            if self._last_done_ts is not None:
                interval = end - self._last_done_ts
                if interval > 0:
                    self._fps = 1.0 / interval
            self._last_done_ts = end

    def stats(self) -> dict[str, float | int]:
        with self._lock:
            values = sorted(self._samples_ms)
            fps = self._fps
        count = len(values)
        if count == 0:
            return {
                "processing_ms": 0.0,
                "p95_ms": 0.0,
                "processing_fps": 0.0,
                "samples": 0,
            }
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

    def enhance_jpeg(self, data: bytes) -> bytes:
        """Return an enhanced JPEG for ``data``; raises on undecodable input."""
        s = self.settings
        # Accurate libjpeg-turbo decode: ~0.43 ms for a 640x480 E88 frame.
        bgr = simplejpeg.decode_jpeg(data, colorspace="BGR", fastdct=False, fastupsample=True)
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        luma_u8, a_ch, b_ch = cv2.split(lab)

        if s.denoise in ("gaussian", "bilateral"):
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
        else:
            # Classic path without base/detail denoising (explicit opt-in).
            luma = luma_u8
            if self._clahe is not None:
                luma = self._clahe.apply(luma)
            if s.usm_amount > 0:
                luma = _unsharp_mask(luma, s.usm_radius, s.usm_amount, s.usm_threshold)
            luma_f = luma.astype(np.float32)

        # 4. Gentle global contrast around the LAB neutral point (1.04).
        if s.contrast_gain != 1.0:
            luma_f = _LAB_NEUTRAL + (luma_f - _LAB_NEUTRAL) * s.contrast_gain

        luma = np.clip(luma_f, 0, 255).astype(np.uint8)

        # 5. Optional second, finer edge-enhancement stage (off by default).
        if s.edge_amount > 0:
            luma = _unsharp_mask(luma, EDGE_RADIUS, s.edge_amount, 0)

        # 6. Chroma noise cleanup (Gaussian on a/b only), then optional gain.
        if s.chroma_sigma > 0:
            a_ch = cv2.GaussianBlur(a_ch, (0, 0), s.chroma_sigma)
            b_ch = cv2.GaussianBlur(b_ch, (0, 0), s.chroma_sigma)
        if self._chroma_lut is not None:
            a_ch = cv2.LUT(a_ch, self._chroma_lut)
            b_ch = cv2.LUT(b_ch, self._chroma_lut)

        out = cv2.cvtColor(cv2.merge([luma, a_ch, b_ch]), cv2.COLOR_LAB2BGR)

        # 7. Optional upscaling (off by default: scale == 1.0).
        if s.scale > 1.0:
            out = cv2.resize(out, None, fx=s.scale, fy=s.scale, interpolation=cv2.INTER_CUBIC)

        # 8. Accurate JPEG encode; 4:2:0 matches the drone's own chroma layout.
        return simplejpeg.encode_jpeg(
            out,
            quality=s.quality,
            colorspace="BGR",
            colorsubsampling="420",
            fastdct=False,
        )
