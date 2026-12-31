from __future__ import annotations

import asyncio
import queue
import threading
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
import simplejpeg

from kestrel_e88.config import EnhancementSettings
from kestrel_e88.models.video_frame import VideoFrame
from kestrel_e88.services import enhance as enhance_module
from kestrel_e88.services import video as video_module
from kestrel_e88.services.enhance import FrameEnhancer, PerformanceMonitor
from kestrel_e88.services.video import FrameHub, VideoPipeline

RAW_FRAME = b"\xff\xd8raw-jpeg\xff\xd9"


def _soft_jpeg(width: int = 160, height: int = 120) -> bytes:
    """Soft, low-contrast synthetic JPEG used to measure enhancement effects."""
    img = np.full((height, width, 3), 110, dtype=np.uint8)
    cv2.rectangle(img, (20, 20), (70, 60), (170, 170, 170), -1)
    cv2.circle(img, (width - 45, height - 40), 18, (60, 60, 60), -1)
    img = cv2.GaussianBlur(img, (0, 0), 2.5)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
    assert ok
    return buf.tobytes()


def _decode(data: bytes) -> np.ndarray:
    return simplejpeg.decode_jpeg(data, colorspace="BGR")


def _laplacian_variance(img: np.ndarray) -> float:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


class _StubEnhancer:
    """Deterministic stand-in for FrameEnhancer with the same public surface."""

    def __init__(self, fn, settings: EnhancementSettings | None = None) -> None:
        self._fn = fn
        self.settings = settings or EnhancementSettings()
        self.calls: list[bytes] = []

    def enhance_jpeg(self, data: bytes) -> bytes:
        self.calls.append(data)
        return self._fn(data)


def test_enhancer_sharpens_and_boosts_contrast_without_resizing() -> None:
    raw = _soft_jpeg()
    enhanced = FrameEnhancer().enhance_jpeg(raw)

    raw_img = _decode(raw)
    enhanced_img = _decode(enhanced)
    assert enhanced[:2] == b"\xff\xd8" and enhanced[-2:] == b"\xff\xd9"
    assert enhanced_img.shape == raw_img.shape

    raw_gray = cv2.cvtColor(raw_img, cv2.COLOR_BGR2GRAY)
    enhanced_gray = cv2.cvtColor(enhanced_img, cv2.COLOR_BGR2GRAY)
    assert _laplacian_variance(enhanced_img) > _laplacian_variance(raw_img) * 1.1
    assert float(enhanced_gray.std()) > float(raw_gray.std())


def _noisy_flat_with_edge_jpeg(seed: int = 7) -> bytes:
    """Flat noisy field plus a soft-edged bar, mimicking a grainy wall + object."""
    rng = np.random.default_rng(seed)
    lum = np.full((120, 160), 150.0, dtype=np.float32)
    lum[:, 100:155] = 90.0
    lum = cv2.GaussianBlur(lum, (0, 0), 1.8)
    lum += rng.normal(0.0, 2.2, size=lum.shape).astype(np.float32)
    img = np.clip(lum, 0, 255).astype(np.uint8)
    bgr = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 88])
    assert ok
    return buf.tobytes()


def test_enhancer_cleans_flat_noise_instead_of_amplifying_it() -> None:
    raw = _noisy_flat_with_edge_jpeg()
    enhanced = FrameEnhancer().enhance_jpeg(raw)

    raw_gray = cv2.cvtColor(_decode(raw), cv2.COLOR_BGR2GRAY).astype(np.float32)
    enh_gray = cv2.cvtColor(_decode(enhanced), cv2.COLOR_BGR2GRAY).astype(np.float32)

    # Flat patch away from the soft edge: high-pass residual (grain) must drop.
    def highpass_std(patch: np.ndarray) -> float:
        low = cv2.GaussianBlur(patch, (0, 0), 2.0)
        return float((patch - low).std())

    raw_noise = highpass_std(raw_gray[10:110, 5:75])
    enh_noise = highpass_std(enh_gray[10:110, 5:75])
    assert enh_noise < raw_noise * 0.9

    # The real edge stays crisp (and is gently enhanced, not smeared away).
    def edge_strength(patch: np.ndarray) -> float:
        gx = cv2.Sobel(patch, cv2.CV_32F, 1, 0, ksize=3)
        return float(np.abs(gx).max())

    raw_edge = edge_strength(raw_gray[20:100, 85:125])
    enh_edge = edge_strength(enh_gray[20:100, 85:125])
    assert enh_edge >= raw_edge * 1.05


def _noisy_scene_jpeg(seed: int, bar_x: int | None = None) -> bytes:
    """Flat noisy wall, optionally with a dark vertical bar at ``bar_x``."""
    rng = np.random.default_rng(seed)
    lum = np.full((120, 160), 150.0, dtype=np.float32)
    if bar_x is not None:
        lum[35:85, bar_x : bar_x + 40] = 70.0
    lum = cv2.GaussianBlur(lum, (0, 0), 1.2)
    lum += rng.normal(0.0, 3.0, size=lum.shape).astype(np.float32)
    bgr = cv2.cvtColor(np.clip(lum, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 88])
    assert ok
    return buf.tobytes()


def _gray(data: bytes) -> np.ndarray:
    return cv2.cvtColor(_decode(data), cv2.COLOR_BGR2GRAY).astype(np.float32)


def _highpass_std(patch: np.ndarray) -> float:
    low = cv2.GaussianBlur(patch, (0, 0), 2.0)
    return float((patch - low).std())


def test_enhancer_temporal_blend_cleans_static_residual_noise() -> None:
    first = _noisy_scene_jpeg(11)
    second = _noisy_scene_jpeg(12)
    # Keep NLM gentle so residual grain reaches the temporal blend and the
    # test measures blending rather than NLM alone.
    temporal = FrameEnhancer(EnhancementSettings(nlmeans_h=2.0))
    temporal.enhance_jpeg(first)
    temporal_out = temporal.enhance_jpeg(second)

    spatial = FrameEnhancer(EnhancementSettings(nlmeans_h=2.0, temporal_alpha=0.0))
    spatial.enhance_jpeg(first)
    spatial_out = spatial.enhance_jpeg(second)

    patch = (slice(10, 110), slice(5, 75))
    temporal_noise = _highpass_std(_gray(temporal_out)[patch])
    spatial_noise = _highpass_std(_gray(spatial_out)[patch])
    assert temporal_noise < spatial_noise * 0.9


def test_enhancer_temporal_blend_does_not_ghost_moving_objects() -> None:
    enhancer = FrameEnhancer()
    enhancer.enhance_jpeg(_noisy_scene_jpeg(1, bar_x=105))
    out = enhancer.enhance_jpeg(_noisy_scene_jpeg(2, bar_x=15))
    gray = _gray(out)

    new_bar = float(gray[45:75, 25:45].mean())
    old_bar = float(gray[45:75, 115:135].mean())
    background = float(gray[45:75, 75:95].mean())
    assert new_bar < 100.0
    assert old_bar > 140.0
    assert abs(old_bar - background) < 12.0


def test_enhancer_temporal_history_resets_after_reset_or_pause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _noisy_scene_jpeg(21)
    follow = _noisy_scene_jpeg(22)
    fresh = FrameEnhancer().enhance_jpeg(follow)

    enhancer = FrameEnhancer()
    enhancer.enhance_jpeg(raw)
    enhancer.reset()
    assert enhancer.enhance_jpeg(follow) == fresh

    monkeypatch.setattr(enhance_module, "TEMPORAL_MAX_GAP_S", 0.01)
    enhancer.enhance_jpeg(raw)
    time.sleep(0.02)
    assert enhancer.enhance_jpeg(follow) == fresh


def test_enhancement_defaults_favor_clean_flat_areas() -> None:
    s = EnhancementSettings()
    assert s.enabled is True
    assert s.denoise == "nlmeans"
    assert 85 <= s.quality <= 90
    assert s.clahe_clip == 0.0  # live tests: CLAHE amplified flat-wall grain
    assert s.usm_radius == 1.4
    assert s.usm_amount == 0.60
    assert s.usm_threshold == 3
    assert s.chroma_sigma == 4.0
    assert s.contrast_gain == 1.03
    assert s.edge_amount == 0.0
    assert s.color_gain == 1.0
    assert s.scale == 1.0
    assert s.nlmeans_h == 3.0
    assert s.temporal_alpha == 0.55


def test_enhancer_upscaling_is_optional_and_off_by_default() -> None:
    raw = _soft_jpeg(160, 120)
    default_img = _decode(FrameEnhancer().enhance_jpeg(raw))
    assert default_img.shape[:2] == (120, 160)

    scaled = FrameEnhancer(EnhancementSettings(scale=1.5)).enhance_jpeg(raw)
    assert _decode(scaled).shape[:2] == (180, 240)


def test_enhancer_optional_stages_run_for_all_modes() -> None:
    raw = _soft_jpeg()
    for denoise in ("nlmeans", "bilateral", "gaussian", "none"):
        for clahe_clip, usm_amount in ((0.0, 0.0), (2.0, 0.5)):
            settings = EnhancementSettings(
                denoise=denoise,
                clahe_clip=clahe_clip,
                usm_amount=usm_amount,
                chroma_sigma=1.0,
                contrast_gain=1.05,
                edge_amount=0.3,
                color_gain=1.1,
                quality=85,
            )
            out = FrameEnhancer(settings).enhance_jpeg(raw)
            assert _decode(out).shape[:2] == (120, 160)


def test_enhancer_rejects_invalid_jpeg() -> None:
    with pytest.raises(ValueError):
        FrameEnhancer().enhance_jpeg(b"not a jpeg")


def test_performance_monitor_tracks_mean_p95_and_fps() -> None:
    monitor = PerformanceMonitor(window=100)
    assert monitor.stats() == {
        "processing_ms": 0.0,
        "p95_ms": 0.0,
        "processing_fps": 0.0,
        "samples": 0,
    }

    # 20 samples of 1..20 ms; starts 20 ms apart, so completions are 21 ms apart.
    for index in range(1, 21):
        start = 0.020 * index
        monitor.record(start, start + index / 1000.0)
    stats = monitor.stats()
    assert stats["samples"] == 20
    assert stats["processing_ms"] == pytest.approx(10.5, abs=0.01)
    # Nearest-rank p95 of 1..20 is the 19th value.
    assert stats["p95_ms"] == pytest.approx(19.0, abs=0.01)
    assert stats["processing_fps"] == pytest.approx(1000.0 / 21.0, abs=0.1)


def test_performance_monitor_fps_ignores_idle_gaps_between_viewers() -> None:
    monitor = PerformanceMonitor(window=100)
    # First viewer: a short burst at 25 fps.
    for index in range(10):
        start = 0.04 * index
        monitor.record(start, start + 0.015)
    # Idle gap of ten minutes, then a second viewer at 25 fps.
    for index in range(10):
        start = 600.0 + 0.04 * index
        monitor.record(start, start + 0.015)
    stats = monitor.stats()
    assert stats["samples"] == 20
    assert stats["processing_fps"] == pytest.approx(25.0, abs=0.1)


def test_pipeline_publishes_raw_and_enhanced_streams_separately() -> None:
    async def scenario() -> None:
        receiver = SimpleNamespace(frame_queue=queue.Queue())
        recorder = SimpleNamespace(is_recording=lambda: False)
        raw_hub, enhanced_hub = FrameHub(), FrameHub()
        enhancer = FrameEnhancer(EnhancementSettings())
        pipeline = VideoPipeline(
            receiver,  # type: ignore[arg-type]
            raw_hub,
            recorder,  # type: ignore[arg-type]
            enhanced_hub=enhanced_hub,
            enhancer=enhancer,
        )
        # Display is raw until an enhanced client is actually watching.
        assert pipeline.display_mode == "raw"
        loop = asyncio.get_running_loop()
        pipeline.start(loop)
        raw_q = raw_hub.register()
        enhanced_q = enhanced_hub.register()
        assert pipeline.display_mode == "enhanced"
        try:
            raw = _soft_jpeg()
            receiver.frame_queue.put(VideoFrame(1, raw, format="jpeg"))
            assert await asyncio.wait_for(raw_q.get(), timeout=1.0) == raw
            enhanced = await asyncio.wait_for(enhanced_q.get(), timeout=2.0)
            assert enhanced != raw
            assert _decode(enhanced).shape[:2] == (120, 160)
            assert pipeline.latest_frame == raw
            assert pipeline.latest_enhanced_frame == enhanced
            assert pipeline.processed_total == 1
            stats = pipeline.enhancement_stats()
            assert stats["enabled"] is True
            assert stats["active"] is True
            assert stats["fallback"] is False
            assert float(stats["processing_ms"]) > 0.0  # type: ignore[arg-type]
            assert stats["clients"] == 1

            # With no enhanced client watching, raw still flows but no CPU is spent
            # enhancing frames.
            enhanced_hub.unregister(enhanced_q)
            receiver.frame_queue.put(VideoFrame(2, RAW_FRAME, format="jpeg"))
            assert await asyncio.wait_for(raw_q.get(), timeout=1.0) == RAW_FRAME
            await asyncio.sleep(0.1)
            assert pipeline.processed_total == 1
            assert raw_hub.client_count() == 1
            assert enhanced_hub.client_count() == 0
        finally:
            raw_hub.unregister(raw_q)
            pipeline.stop()

    asyncio.run(scenario())


def test_pipeline_enhanced_stream_falls_back_to_raw_when_disabled() -> None:
    async def scenario() -> None:
        receiver = SimpleNamespace(frame_queue=queue.Queue())
        recorder = SimpleNamespace(is_recording=lambda: False)
        hub = FrameHub()
        pipeline = VideoPipeline(receiver, hub, recorder)  # type: ignore[arg-type]
        assert pipeline.enhancement_enabled is False
        assert pipeline.display_mode == "raw"
        loop = asyncio.get_running_loop()
        pipeline.start(loop)
        q = hub.register()
        try:
            receiver.frame_queue.put(VideoFrame(1, RAW_FRAME, format="jpeg"))
            assert await asyncio.wait_for(q.get(), timeout=1.0) == RAW_FRAME
        finally:
            hub.unregister(q)
            pipeline.stop()

    asyncio.run(scenario())


def test_pipeline_latest_only_buffer_skips_outdated_frames() -> None:
    async def scenario() -> None:
        receiver = SimpleNamespace(frame_queue=queue.Queue())
        recorder = SimpleNamespace(is_recording=lambda: False)
        enhanced_hub = FrameHub()
        started = threading.Event()
        release = threading.Event()

        def slow_enhance(data: bytes) -> bytes:
            if data == b"f1":
                started.set()
                assert release.wait(timeout=3.0)
            return b"E:" + data

        enhancer = _StubEnhancer(slow_enhance)
        pipeline = VideoPipeline(
            receiver,  # type: ignore[arg-type]
            FrameHub(),
            recorder,  # type: ignore[arg-type]
            enhanced_hub=enhanced_hub,
            enhancer=enhancer,  # type: ignore[arg-type]
        )
        loop = asyncio.get_running_loop()
        pipeline.start(loop)
        q = enhanced_hub.register()
        try:
            receiver.frame_queue.put(VideoFrame(1, b"f1", format="jpeg"))
            assert await asyncio.to_thread(started.wait, 1.0)
            for seq in (2, 3, 4):
                receiver.frame_queue.put(VideoFrame(seq, f"f{seq}".encode(), format="jpeg"))
            # Wait until the pump has overwritten the pending slot with f4.
            for _ in range(100):
                if pipeline.skipped_total == 2:
                    break
                await asyncio.sleep(0.01)
            assert pipeline.skipped_total == 2
            release.set()
            # The hub keeps only the newest frame per client, so f1 may be
            # overwritten by f4 before the client reads it; f4 must arrive.
            for _ in range(100):
                if pipeline.processed_total == 2:
                    break
                await asyncio.sleep(0.01)
            assert pipeline.processed_total == 2
            assert await asyncio.wait_for(q.get(), timeout=2.0) == b"E:f4"
            assert enhancer.calls == [b"f1", b"f4"]
        finally:
            release.set()
            enhanced_hub.unregister(q)
            pipeline.stop()

    asyncio.run(scenario())


def test_pipeline_falls_back_to_raw_after_repeated_enhancer_failures() -> None:
    async def scenario() -> None:
        receiver = SimpleNamespace(frame_queue=queue.Queue())
        recorder = SimpleNamespace(is_recording=lambda: False)
        enhanced_hub = FrameHub()

        def failing(_data: bytes) -> bytes:
            raise RuntimeError("boom")

        enhancer = _StubEnhancer(failing)
        pipeline = VideoPipeline(
            receiver,  # type: ignore[arg-type]
            FrameHub(),
            recorder,  # type: ignore[arg-type]
            enhanced_hub=enhanced_hub,
            enhancer=enhancer,  # type: ignore[arg-type]
        )
        loop = asyncio.get_running_loop()
        pipeline.start(loop)
        q = enhanced_hub.register()
        try:
            frames = [f"raw-{i}".encode() for i in range(5)]
            received: list[bytes] = []

            async def collect() -> None:
                for _ in range(len(frames)):
                    received.append(await asyncio.wait_for(q.get(), timeout=2.0))

            collector = asyncio.create_task(collect())
            for seq, raw in enumerate(frames, start=1):
                receiver.frame_queue.put(VideoFrame(seq, raw, format="jpeg"))
                await asyncio.sleep(0.05)
            await asyncio.wait_for(collector, timeout=3.0)

            assert received == frames
            assert pipeline.failed_total == pipeline.MAX_CONSECUTIVE_FAILURES
            assert pipeline.processed_total == 0
            assert len(enhancer.calls) == pipeline.MAX_CONSECUTIVE_FAILURES
            assert pipeline.display_mode == "raw"
            stats = pipeline.enhancement_stats()
            assert stats["enabled"] is True
            assert stats["active"] is False
            assert stats["fallback"] is True
            assert pipeline.latest_enhanced_frame == frames[-1]
        finally:
            enhanced_hub.unregister(q)
            pipeline.stop()

    asyncio.run(scenario())


def test_pipeline_stall_closes_both_raw_and_enhanced_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(video_module, "STREAM_STALL_TIMEOUT_S", 0.05)
        receiver = SimpleNamespace(frame_queue=queue.Queue())
        recorder = SimpleNamespace(is_recording=lambda: False)
        raw_hub, enhanced_hub = FrameHub(), FrameHub()
        pipeline = VideoPipeline(
            receiver,  # type: ignore[arg-type]
            raw_hub,
            recorder,  # type: ignore[arg-type]
            enhanced_hub=enhanced_hub,
            enhancer=FrameEnhancer(EnhancementSettings()),
        )
        loop = asyncio.get_running_loop()
        pipeline.start(loop)
        raw_q = raw_hub.register()
        enhanced_q = enhanced_hub.register()
        try:
            assert await asyncio.wait_for(raw_q.get(), timeout=2.0) is None
            assert await asyncio.wait_for(enhanced_q.get(), timeout=2.0) is None
        finally:
            raw_hub.unregister(raw_q)
            enhanced_hub.unregister(enhanced_q)
            pipeline.stop()

    asyncio.run(scenario())


def test_enhancement_settings_clamp_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    from kestrel_e88.config import Settings

    monkeypatch.setenv("ENHANCE_ENABLED", "false")
    monkeypatch.setenv("ENHANCE_QUALITY", "200")
    monkeypatch.setenv("ENHANCE_DENOISE", "bogus")
    monkeypatch.setenv("ENHANCE_SCALE", "9")
    monkeypatch.setenv("ENHANCE_USM_AMOUNT", "-1")
    monkeypatch.setenv("ENHANCE_CHROMA_SIGMA", "99")
    monkeypatch.setenv("ENHANCE_CONTRAST_GAIN", "9")
    monkeypatch.setenv("ENHANCE_NLM_H", "99")
    monkeypatch.setenv("ENHANCE_TEMPORAL_ALPHA", "9")
    settings = Settings.load()
    assert settings.enhancement.enabled is False
    assert settings.enhancement.quality == 95
    assert settings.enhancement.denoise == "nlmeans"
    assert settings.enhancement.scale == 2.0
    assert settings.enhancement.usm_amount == 0.0
    assert settings.enhancement.chroma_sigma == 6.0
    assert settings.enhancement.contrast_gain == 1.3
    assert settings.enhancement.nlmeans_h == 20.0
    assert settings.enhancement.temporal_alpha == 0.9
    # CLAHE stays off unless explicitly configured.
    assert settings.enhancement.clahe_clip == 0.0


def test_stage_timings_are_recorded_and_exposed_in_pipeline_stats() -> None:
    enhancer = FrameEnhancer(EnhancementSettings(denoise="none"))
    initial = enhancer.stage_timings()
    assert set(initial) == {"decode", "denoise", "sharpen", "color", "encode", "total"}
    assert all(value == 0.0 for value in initial.values())

    enhancer.enhance_jpeg(_soft_jpeg())
    timings = enhancer.stage_timings()
    assert set(timings) == set(initial)
    assert all(value >= 0.0 for value in timings.values())
    assert timings["total"] > 0.0
    # Returned dict is a copy; mutating it must not affect the enhancer.
    timings["decode"] = -1.0
    assert enhancer.stage_timings()["decode"] >= 0.0

    pipeline = VideoPipeline(
        SimpleNamespace(frame_queue=queue.Queue()),  # type: ignore[arg-type]
        FrameHub(),
        SimpleNamespace(is_recording=lambda: False),  # type: ignore[arg-type]
        enhanced_hub=FrameHub(),
        enhancer=enhancer,
    )
    stats = pipeline.enhancement_stats()
    assert stats["stages_ms"]["total"] > 0.0  # type: ignore[index]
    assert "opencv_threads" in stats["settings"]  # type: ignore[operator]

    no_enhancer = VideoPipeline(
        SimpleNamespace(frame_queue=queue.Queue()),  # type: ignore[arg-type]
        FrameHub(),
        SimpleNamespace(is_recording=lambda: False),  # type: ignore[arg-type]
        enhanced_hub=FrameHub(),
        enhancer=None,
    )
    assert "stages_ms" not in no_enhancer.enhancement_stats()


def test_opencv_thread_cap_is_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(enhance_module.cv2, "setNumThreads", lambda count: calls.append(count))
    FrameEnhancer(EnhancementSettings(opencv_threads=0))
    assert calls == []
    FrameEnhancer(EnhancementSettings(opencv_threads=2))
    assert calls == [2]
    assert EnhancementSettings(opencv_threads=2).as_dict()["opencv_threads"] == 2
