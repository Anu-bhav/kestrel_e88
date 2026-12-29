"""Save consecutive validated raw JPEG frames from a running server's /mjpeg.

Used to refresh real-drone captures for the benchmarks and README image
builder: the current chain reads ``/tmp/kestrel_bench/live_now/frame_*.jpg``
(pass it as ``out_dir``), while historical scripts read
``/tmp/kestrel_bench/live_raw/frame_*.jpg``.

Usage:
  .venv/bin/python scratch/capture_live_frames.py \
      [base_url] [out_dir] [count]

Defaults: base_url=http://127.0.0.1:8000, out_dir=/tmp/kestrel_bench/live_raw,
count=133. Nothing is written by the application; this is a scratch helper.
"""

from __future__ import annotations

import sys
import time
import urllib.request
from pathlib import Path

BOUNDARY = b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"


def main() -> None:
    base = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
    out_dir = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/kestrel_bench/live_raw")
    count = int(sys.argv[3]) if len(sys.argv) > 3 else 133
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("frame_*.jpg"):
        old.unlink()

    saved = 0
    started = time.monotonic()
    with urllib.request.urlopen(base + "/mjpeg", timeout=10) as resp:
        buf = b""
        while saved < count:
            chunk = resp.read1(65536)
            if not chunk:
                break
            buf += chunk
            while True:
                start = buf.find(BOUNDARY)
                if start == -1:
                    break
                end = buf.find(b"\r\n" + BOUNDARY, start + len(BOUNDARY))
                if end == -1:
                    break
                frame = buf[start + len(BOUNDARY) : end]
                buf = buf[end + 2 :]
                if frame[:2] != b"\xff\xd8" or frame[-2:] != b"\xff\xd9":
                    continue
                (out_dir / f"frame_{saved:03d}.jpg").write_bytes(frame)
                saved += 1
                if saved >= count:
                    break
    elapsed = time.monotonic() - started
    print(
        f"saved {saved} frames to {out_dir} in {elapsed:.2f} s "
        f"({saved / elapsed if elapsed > 0 else 0:.1f} fps)"
    )
    if saved < count:
        raise SystemExit(f"stream ended early: {saved}/{count}")


if __name__ == "__main__":
    main()
