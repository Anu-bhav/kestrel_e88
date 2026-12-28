from __future__ import annotations

import asyncio
import queue
from types import SimpleNamespace

from kestrel_e88.models.video_frame import VideoFrame
from kestrel_e88.services.video import FrameHub, VideoPipeline


def test_frame_hub_fans_out_and_keeps_only_newest_frames() -> None:
    hub = FrameHub(per_client_queue_size=2)
    first = hub.register()
    second = hub.register()
    assert hub.client_count() == 2

    for index in range(3):
        hub.publish_nowait(f"frame-{index}".encode())
    assert first.qsize() == 2
    assert first.get_nowait() == b"frame-1"
    assert first.get_nowait() == b"frame-2"
    assert second.get_nowait() == b"frame-1"

    hub.publish_nowait(None)
    assert first.get_nowait() is None
    hub.unregister(first)
    assert hub.client_count() == 1


def test_pipeline_publishes_raw_jpeg_and_stall_signal() -> None:
    async def scenario() -> None:
        receiver = SimpleNamespace(frame_queue=queue.Queue())
        recorder = SimpleNamespace(is_recording=lambda: False)
        hub = FrameHub()
        pipeline = VideoPipeline(receiver, hub, recorder)  # type: ignore[arg-type]
        loop = asyncio.get_running_loop()
        pipeline.start(loop)
        q = hub.register()
        try:
            raw_jpeg = b"\xff\xd8raw-jpeg\xff\xd9"
            receiver.frame_queue.put(VideoFrame(1, raw_jpeg, format="jpeg"))
            assert await asyncio.wait_for(q.get(), timeout=1.0) == raw_jpeg
            assert pipeline.latest_frame == raw_jpeg
            assert pipeline.latest_frame_ts > 0.0

            # A None publish closes existing MJPEG clients on stream stall.
            hub.publish_nowait(None)
            assert await asyncio.wait_for(q.get(), timeout=1.0) is None
        finally:
            hub.unregister(q)
            pipeline.stop()

    asyncio.run(scenario())
