from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class VideoFrame:
    """A decoded JPEG frame from the drone's video stream."""

    frame_id: int
    data: bytes
    format: str = "jpeg"
    timestamp: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        if not self.data:
            raise ValueError("VideoFrame.data must not be empty")

    @property
    def size(self) -> int:
        return len(self.data)

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return f"VideoFrame(id={self.frame_id}, format={self.format}, size={self.size})"
