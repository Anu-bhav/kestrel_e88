from __future__ import annotations

from kestrel_e88.web.ui import _axis_pair_html, video_is_live


def test_axis_pair_html_centres_and_moves_dots() -> None:
    centred = _axis_pair_html({"roll": 0.0, "pitch": 0.0, "yaw": 0.0, "throttle": 0.0})
    assert centred.count('class="axis-box"') == 2
    assert centred.count("left:50.0%;top:50.0%") == 2
    assert "Move · Roll / Pitch" in centred
    assert "Turn / Alt · Yaw / Throttle" in centred

    moved = _axis_pair_html({"roll": 1.0, "pitch": 1.5, "yaw": -0.5, "throttle": 2.0})
    # Roll/pitch dot: full right, up (pitch clamped to +1). Yaw/throttle dot:
    # half left, up (throttle clamped to +1).
    assert moved.count("left:90.0%;top:10.0%") == 1
    assert moved.count("left:30.0%;top:10.0%") == 1


def test_video_is_live_handles_missing_fresh_and_stale_frames() -> None:
    assert video_is_live(0.0, 100.0) is False
    assert video_is_live(99.5, 100.0) is True
    assert video_is_live(99.0, 100.0) is True
    assert video_is_live(97.9, 100.0) is False
