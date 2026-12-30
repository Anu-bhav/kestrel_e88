from __future__ import annotations

import asyncio
import queue
import threading
import time
from types import SimpleNamespace

import pytest

import kestrel_e88.services.video as video_module
from kestrel_e88.config import EnhancementSettings
from kestrel_e88.models.video_frame import VideoFrame
from kestrel_e88.services.enhance import FrameEnhancer
from kestrel_e88.services.video import (
    ENHANCE_TIMEOUT_S,
    STREAM_STALL_TIMEOUT_S,
    VIDEO_LIVE_TIMEOUT_S,
    FrameHub,
    VideoPipeline,
    VideoReceiverService,
    frame_is_live,
)
from kestrel_e88.web.api import MJPEG_HEADERS, _mjpeg_response


def test_frame_hub_default_is_latest_only_and_rejects_bad_size() -> None:
    hub = FrameHub()
    q = hub.register()
    assert q.maxsize == 1
    hub.publish_nowait(b"frame-0")
    hub.publish_nowait(b"frame-1")
    hub.publish_nowait(b"frame-2")
    assert q.get_nowait() == b"frame-2"
    hub.publish_nowait(None)
    assert q.get_nowait() is None
    with pytest.raises(ValueError):
        FrameHub(per_client_queue_size=0)


def test_display_mode_requires_watching_enhanced_client_and_active_enhancer() -> None:
    raw_hub, enhanced_hub = FrameHub(), FrameHub()
    recorder = SimpleNamespace(is_recording=lambda: False)
    pipeline = VideoPipeline(
        SimpleNamespace(frame_queue=queue.Queue()),  # type: ignore[arg-type]
        raw_hub,
        recorder,  # type: ignore[arg-type]
        enhanced_hub=enhanced_hub,
        enhancer=FrameEnhancer(EnhancementSettings(denoise="none")),
    )
    assert pipeline.enhancement_enabled is True
    assert pipeline.enhancement_active is True
    assert pipeline.display_mode == "raw"
    q = enhanced_hub.register()
    try:
        assert pipeline.display_mode == "enhanced"
        stats = pipeline.enhancement_stats()
        assert stats["active"] is True
        assert stats["fallback"] is False
        assert stats["clients"] == 1
        pipeline._enhance_fallback = True
        assert pipeline.enhancement_active is False
        assert pipeline.display_mode == "raw"
        assert pipeline.enhancement_stats()["fallback"] is True
    finally:
        enhanced_hub.unregister(q)
    assert pipeline.display_mode == "raw"

    disabled = VideoPipeline(
        SimpleNamespace(frame_queue=queue.Queue()),  # type: ignore[arg-type]
        raw_hub,
        recorder,  # type: ignore[arg-type]
        enhanced_hub=enhanced_hub,
        enhancer=None,
    )
    q = enhanced_hub.register()
    try:
        assert disabled.enhancement_enabled is False
        assert disabled.display_mode == "raw"
    finally:
        enhanced_hub.unregister(q)


def test_mjpeg_generator_streams_frame_then_closes_on_stall(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import kestrel_e88.web.api as api_module

    assert MJPEG_HEADERS == {
        "Cache-Control": "no-store",
        "Pragma": "no-cache",
        "X-Accel-Buffering": "no",
    }
    assert STREAM_STALL_TIMEOUT_S > 0
    monkeypatch.setattr(api_module, "STREAM_STALL_TIMEOUT_S", 0.08)

    async def scenario() -> None:
        core = SimpleNamespace(pipeline=SimpleNamespace(latest_frame_ts=time.monotonic()))
        hub = FrameHub()
        response = _mjpeg_response(hub, core)  # type: ignore[arg-type]
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        assert response.headers["x-accel-buffering"] == "no"
        assert response.media_type == "multipart/x-mixed-replace; boundary=frame"

        async def publish() -> None:
            await asyncio.sleep(0.02)
            hub.publish_nowait(b"\xff\xd8frame\xff\xd9")

        publisher = asyncio.create_task(publish())
        iterator = response.body_iterator
        chunk = await asyncio.wait_for(anext(iterator), timeout=1.0)
        assert b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" in chunk
        assert chunk.endswith(b"\xff\xd8frame\xff\xd9\r\n")
        assert hub.client_count() == 1

        # No further publishes arrive: once this hub's own publish timestamp
        # goes stale, the generator closes the stream and unregisters.
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(anext(iterator), timeout=1.0)
        assert hub.client_count() == 0
        await publisher

    asyncio.run(scenario())


def test_frame_is_live_and_hub_publish_timestamps() -> None:
    assert frame_is_live(0.0, 100.0) is False
    assert frame_is_live(99.5, 100.0) is True
    assert frame_is_live(97.9, 100.0) is False
    assert frame_is_live(98.0, 100.0) is True  # boundary is live
    assert VIDEO_LIVE_TIMEOUT_S == 2.0
    assert ENHANCE_TIMEOUT_S == 2.0

    hub = FrameHub()
    assert hub.last_publish_ts == 0.0
    hub.publish_nowait(b"frame")
    first = hub.last_publish_ts
    assert first > 0.0
    time.sleep(0.01)
    hub.publish_nowait(None)  # explicit stall publish also updates the clock
    assert hub.last_publish_ts > first


def test_mjpeg_enhanced_stall_is_independent_of_fresh_raw_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import kestrel_e88.web.api as api_module

    monkeypatch.setattr(api_module, "STREAM_STALL_TIMEOUT_S", 0.05)

    async def scenario() -> None:
        raw_hub, enhanced_hub = FrameHub(), FrameHub()
        core = SimpleNamespace(pipeline=SimpleNamespace(latest_frame_ts=0.0))
        raw_response = _mjpeg_response(raw_hub, core)  # type: ignore[arg-type]
        enhanced_response = _mjpeg_response(enhanced_hub, core)  # type: ignore[arg-type]
        assert raw_response is not enhanced_response
        # The raw feed is fresh, but the enhanced hub never publishes: the
        # enhanced generator must not use the raw feed's timestamp.
        raw_hub.publish_nowait(b"\xff\xd8raw\xff\xd9")
        enhanced_chunks = [
            chunk async for chunk in enhanced_response.body_iterator
        ]
        assert enhanced_chunks == []
        assert enhanced_hub.client_count() == 0
        assert raw_hub.last_publish_ts > 0.0

    asyncio.run(scenario())


def test_mjpeg_generator_closes_new_client_during_startup_stall(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import kestrel_e88.web.api as api_module

    monkeypatch.setattr(api_module, "STREAM_STALL_TIMEOUT_S", 0.05)

    async def scenario() -> None:
        core = SimpleNamespace(pipeline=SimpleNamespace(latest_frame_ts=0.0))
        hub = FrameHub()
        response = _mjpeg_response(hub, core)  # type: ignore[arg-type]
        chunks = [chunk async for chunk in response.body_iterator]
        assert chunks == []
        assert hub.client_count() == 0

    asyncio.run(scenario())


def test_receiver_restart_emits_diagnostics_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class DeadAdapter:
        instances = 0

        def __init__(self, drone_ip: str, control_port: int, video_port: int) -> None:
            type(self).instances += 1

        def start(self) -> None:
            return None

        def is_running(self) -> bool:
            return False

        def stop(self) -> None:
            return None

    monkeypatch.setattr(video_module, "E88VideoProtocolAdapter", DeadAdapter)
    events: list[tuple[str, dict[str, object]]] = []
    receiver = VideoReceiverService(
        "127.0.0.1",
        1,
        2,
        event_sink=lambda event, **fields: events.append((event, fields)),
    )
    receiver.restart_backoff_initial_s = 0.01
    receiver.restart_backoff_s = 0.01
    receiver.restart_backoff_max_s = 0.02
    receiver.start()
    try:
        deadline = time.monotonic() + 1.0
        while len(events) < 2 and time.monotonic() < deadline:
            time.sleep(0.005)
        assert len(events) >= 2
        assert all(name == "receiver_restart" for name, _ in events)
        assert all(fields["delay_s"] in {0.01, 0.02} for _, fields in events)
        assert DeadAdapter.instances >= 2
    finally:
        receiver.stop()
    assert receiver.is_running() is False


def test_pipeline_emits_stall_and_resume_events(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(video_module, "STREAM_STALL_TIMEOUT_S", 0.05)
        receiver = SimpleNamespace(frame_queue=queue.Queue())
        recorder = SimpleNamespace(is_recording=lambda: False)
        events: list[tuple[str, dict[str, object]]] = []
        pipeline = VideoPipeline(
            receiver,  # type: ignore[arg-type]
            FrameHub(),
            recorder,  # type: ignore[arg-type]
            event_sink=lambda event, **fields: events.append((event, fields)),
        )
        loop = asyncio.get_running_loop()
        pipeline.start(loop)
        try:
            deadline = time.monotonic() + 1.0
            while not any(name == "video_stall" for name, _ in events):
                assert time.monotonic() < deadline
                await asyncio.sleep(0.01)
            receiver.frame_queue.put(VideoFrame(1, b"\xff\xd8x\xff\xd9", format="jpeg"))
            deadline = time.monotonic() + 1.0
            while not any(name == "video_resumed" for name, _ in events):
                assert time.monotonic() < deadline
                await asyncio.sleep(0.01)
            assert pipeline.latest_frame == b"\xff\xd8x\xff\xd9"
        finally:
            pipeline.stop()

    asyncio.run(scenario())


class _BlockingFirstEnhancer:
    """Fake enhancer that hangs on its first call and succeeds afterwards."""

    def __init__(self) -> None:
        self.settings = EnhancementSettings(denoise="none")
        self.release = threading.Event()
        self.calls = 0
        self._lock = threading.Lock()

    def enhance_jpeg(self, raw: bytes) -> bytes:
        with self._lock:
            self.calls += 1
            call = self.calls
        if call == 1:
            self.release.wait(5.0)
            return b"late:" + raw
        return b"enhanced:" + raw


def test_hung_enhancer_times_out_to_raw_fallback_then_manual_reset_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(video_module, "ENHANCE_TIMEOUT_S", 0.1)

    async def scenario() -> None:
        receiver = SimpleNamespace(frame_queue=queue.Queue())
        recorder = SimpleNamespace(is_recording=lambda: False)
        raw_hub, enhanced_hub = FrameHub(), FrameHub()
        enhancer = _BlockingFirstEnhancer()
        events: list[tuple[str, dict[str, object]]] = []
        pipeline = VideoPipeline(
            receiver,  # type: ignore[arg-type]
            raw_hub,
            recorder,  # type: ignore[arg-type]
            enhanced_hub=enhanced_hub,
            enhancer=enhancer,  # type: ignore[arg-type]
            event_sink=lambda event, **fields: events.append((event, fields)),
        )
        q = enhanced_hub.register()
        loop = asyncio.get_running_loop()
        pipeline.start(loop)
        try:
            raw1 = b"\xff\xd8one\xff\xd9"
            receiver.frame_queue.put(VideoFrame(1, raw1, format="jpeg"))
            fallback = await asyncio.wait_for(q.get(), timeout=2.0)
            assert fallback == raw1  # fallback passes the untouched raw frame
            stats = pipeline.enhancement_stats()
            assert stats["fallback"] is True
            assert stats["state"] == "fallback"
            assert stats["timeout_total"] == 1
            assert stats["last_failure_reason"] == "timeout"
            assert stats["failed_total"] == 0
            health = pipeline.health_snapshot()
            assert health["enhancer"]["state"] == "fallback"
            assert health["enhancer"]["fallback"] is True
            assert health["enhancer"]["timeout_total"] == 1
            assert any(name == "enhancement_timeout" for name, _ in events)
            assert any(
                name == "enhancement_fallback"
                and fields.get("reason") == "timeout"
                for name, fields in events
            )

            # Manual recovery clears fallback and starts a fresh worker
            # generation while the old hung call is still blocked.
            assert pipeline.reset_enhancement() is True
            assert pipeline.enhancement_stats()["fallback"] is False
            raw2 = b"\xff\xd8two\xff\xd9"
            receiver.frame_queue.put(VideoFrame(2, raw2, format="jpeg"))
            enhanced = await asyncio.wait_for(q.get(), timeout=2.0)
            assert enhanced == b"enhanced:" + raw2
            deadline = time.monotonic() + 1.0
            while pipeline.enhancement_stats()["processed_total"] < 1:
                assert time.monotonic() < deadline
                await asyncio.sleep(0.01)
            assert pipeline.health_snapshot()["enhancer"]["state"] == "active"
            assert any(name == "enhancement_reset" for name, _ in events)

            # The stale hung call returns late and must be discarded.
            enhancer.release.set()
            await asyncio.sleep(0.1)
            with pytest.raises(asyncio.QueueEmpty):
                q.get_nowait()
        finally:
            enhancer.release.set()
            enhanced_hub.unregister(q)
            pipeline.stop()

    asyncio.run(scenario())


class _FailingEnhancer:
    def __init__(self) -> None:
        self.settings = EnhancementSettings(denoise="none")

    def enhance_jpeg(self, _raw: bytes) -> bytes:
        raise RuntimeError("enhancer exploded")


def test_failed_enhancer_falls_back_to_raw_frames() -> None:
    async def scenario() -> None:
        receiver = SimpleNamespace(frame_queue=queue.Queue())
        recorder = SimpleNamespace(is_recording=lambda: False)
        enhanced_hub = FrameHub()
        events: list[tuple[str, dict[str, object]]] = []
        pipeline = VideoPipeline(
            receiver,  # type: ignore[arg-type]
            FrameHub(),
            recorder,  # type: ignore[arg-type]
            enhanced_hub=enhanced_hub,
            enhancer=_FailingEnhancer(),  # type: ignore[arg-type]
            event_sink=lambda event, **fields: events.append((event, fields)),
        )
        pipeline.MAX_CONSECUTIVE_FAILURES = 2
        q = enhanced_hub.register()
        loop = asyncio.get_running_loop()
        pipeline.start(loop)
        try:
            raw = b"\xff\xd8bad\xff\xd9"
            receiver.frame_queue.put(VideoFrame(1, raw, format="jpeg"))
            # First failure publishes a raw fallback frame immediately.
            first = await asyncio.wait_for(q.get(), timeout=2.0)
            assert first == raw
            receiver.frame_queue.put(VideoFrame(2, raw, format="jpeg"))
            deadline = time.monotonic() + 2.0
            while not pipeline.enhancement_stats()["fallback"]:
                assert time.monotonic() < deadline
                await asyncio.sleep(0.01)
            stats = pipeline.enhancement_stats()
            assert stats["fallback"] is True
            assert stats["failed_total"] >= 2
            assert str(stats["last_failure_reason"]).startswith("exception:")
            assert any(name == "enhancement_fallback" for name, _ in events)
            # Further raw frames keep reaching enhanced clients after fallback.
            while not q.empty():
                q.get_nowait()
            raw3 = b"\xff\xd8raw3\xff\xd9"
            receiver.frame_queue.put(VideoFrame(3, raw3, format="jpeg"))
            fallback = await asyncio.wait_for(q.get(), timeout=2.0)
            assert fallback == raw3
        finally:
            enhanced_hub.unregister(q)
            pipeline.stop()

    asyncio.run(scenario())


def test_pipeline_skips_publishing_when_no_clients_but_updates_state() -> None:
    async def scenario() -> None:
        receiver = SimpleNamespace(frame_queue=queue.Queue())
        fed: list[bytes] = []
        recorder = SimpleNamespace(is_recording=lambda: True, feed=fed.append)
        raw_hub, enhanced_hub = FrameHub(), FrameHub()
        plugin_frames: list[object] = []
        pipeline = VideoPipeline(
            receiver,  # type: ignore[arg-type]
            raw_hub,
            recorder,  # type: ignore[arg-type]
            plugin_sink=plugin_frames.append,
            enhanced_hub=enhanced_hub,
            enhancer=None,  # raw fallback path for the enhanced hub
        )
        loop = asyncio.get_running_loop()
        pipeline.start(loop)
        try:
            raw1 = b"\xff\xd8idle\xff\xd9"
            receiver.frame_queue.put(VideoFrame(1, raw1, format="jpeg"))
            deadline = time.monotonic() + 1.0
            while pipeline.latest_frame != raw1:
                assert time.monotonic() < deadline
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)
            assert fed == [raw1]
            assert len(plugin_frames) == 1
            assert pipeline.latest_enhanced_frame == raw1
            assert pipeline.latest_frame_ts > 0.0
            assert pipeline.latest_enhanced_ts > 0.0
            # With zero clients neither hub fans frames out.
            assert raw_hub.last_publish_ts == 0.0
            assert enhanced_hub.last_publish_ts == 0.0
            assert raw_hub.client_count() == 0
            assert enhanced_hub.client_count() == 0

            # Once a raw client watches, frames are published to it.
            raw_q = raw_hub.register()
            raw2 = b"\xff\xd8live\xff\xd9"
            receiver.frame_queue.put(VideoFrame(2, raw2, format="jpeg"))
            published = await asyncio.wait_for(raw_q.get(), timeout=1.0)
            assert published == raw2
            assert raw_hub.last_publish_ts > 0.0
            raw_hub.unregister(raw_q)
        finally:
            pipeline.stop()

    asyncio.run(scenario())
