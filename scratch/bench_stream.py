"""Measure live raw vs enhanced MJPEG streams from a running Kestrel server.

Usage:  .venv/bin/python scratch/bench_stream.py [base_url] [seconds]
Connects to /mjpeg and /mjpeg/enhanced concurrently, counts unique frames,
reports bytes/frame, resolution and the server's /status enhancement block.
"""

from __future__ import annotations

import json
import statistics
import sys
import threading
import time
import urllib.request

import cv2
import numpy as np


def read_stream(url: str, duration: float, out: dict) -> None:
    sizes: list[int] = []
    stamps: list[float] = []
    shape = None
    errors = 0
    boundary = b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            buf = b""
            deadline = time.monotonic() + duration
            while time.monotonic() < deadline:
                chunk = resp.read1(65536)
                if not chunk:
                    break
                buf += chunk
                while True:
                    start = buf.find(boundary)
                    if start == -1:
                        break
                    end = buf.find(b"\r\n" + boundary, start + len(boundary))
                    if end == -1:
                        # final frame of stream may end with \r\n only
                        break
                    frame = buf[start + len(boundary) : end]
                    buf = buf[end + 2 :]
                    if frame[:2] != b"\xff\xd8" or frame[-2:] != b"\xff\xd9":
                        errors += 1
                        continue
                    sizes.append(len(frame))
                    stamps.append(time.monotonic())
                    if shape is None:
                        img = cv2.imdecode(np.frombuffer(frame, np.uint8), cv2.IMREAD_COLOR)
                        shape = None if img is None else (img.shape[1], img.shape[0])
    except Exception as exc:  # pragma: no cover - diagnostic script
        out["exception"] = repr(exc)
    gaps = [b - a for a, b in zip(stamps, stamps[1:]) if b > a]
    out.update(
        frames=len(sizes),
        fps=round(len(sizes) / duration, 1),
        bytes_avg=round(statistics.fmean(sizes), 0) if sizes else 0,
        bytes_min=min(sizes) if sizes else 0,
        bytes_max=max(sizes) if sizes else 0,
        resolution=shape,
        frame_interval_ms_p95=round(sorted(gaps)[int(0.95 * (len(gaps) - 1))] * 1000, 1)
        if gaps
        else None,
        errors=errors,
    )


def main() -> None:
    base = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8001").rstrip("/")
    duration = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0
    streams = {
        "raw": base + "/mjpeg",
        "enhanced": base + "/mjpeg/enhanced",
    }
    results: dict[str, dict] = {name: {} for name in streams}
    threads = [
        threading.Thread(target=read_stream, args=(url, duration, results[name]))
        for name, url in streams.items()
    ]
    for t in threads:
        t.start()
    time.sleep(min(1.0, duration / 3))
    with urllib.request.urlopen(base + "/status", timeout=5) as resp:
        during = json.load(resp)
    for t in threads:
        t.join()
    for name in streams:
        print(f"{name:9s}", json.dumps(results[name]))
    video = during["video"]
    print(
        "status during:",
        json.dumps(
            {
                "display": video["display"],
                "mjpeg_clients": video["mjpeg_clients"],
                "enhancement": {k: v for k, v in video["enhancement"].items() if k != "settings"},
            }
        ),
    )
    with urllib.request.urlopen(base + "/status", timeout=5) as resp:
        after = json.load(resp)
    enh = after["video"]["enhancement"]
    print(
        "status after: ",
        json.dumps(
            {
                "clients_total": after["video"]["mjpeg_clients"],
                "raw_clients": after["video"]["mjpeg_clients_raw"],
                "enhanced_clients": after["video"]["mjpeg_clients_enhanced"],
                "processed_total": enh["processed_total"],
                "skipped_total": enh["skipped_total"],
                "failed_total": enh["failed_total"],
                "processing_ms": enh["processing_ms"],
                "p95_ms": enh["p95_ms"],
                "processing_fps": enh["processing_fps"],
                "samples": enh["samples"],
            }
        ),
    )


if __name__ == "__main__":
    main()
