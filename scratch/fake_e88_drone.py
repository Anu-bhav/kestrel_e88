"""Fake E88 video sender for isolated localhost UI tests.

Binds a localhost UDP port, answers the `Bv` start command from the Kestrel
video receiver and pushes TZH-framed JPEGs back to the client's source address.
"""

from __future__ import annotations

import argparse
import select
import socket
import time

import cv2


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--video-port", type=int, default=18080)
    parser.add_argument("--image", default="/tmp/kestrel_bus.jpg")
    parser.add_argument("--fps", type=float, default=15.0)
    args = parser.parse_args()

    img = cv2.imread(args.image)
    if img is None:
        raise SystemExit(f"cannot read {args.image}")
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 60])
    if not ok:
        raise SystemExit("jpeg encode failed")
    jpeg = buf.tobytes()
    chunks = [jpeg[i : i + 30000] for i in range(0, len(jpeg), 30000)]

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", args.video_port))
    sock.setblocking(False)

    client: tuple[str, int] | None = None
    seq = 0
    frames = 0
    next_send = 0.0
    interval = 1.0 / args.fps
    print(
        f"fake drone: {len(jpeg)} bytes in {len(chunks)} chunks, "
        f"{img.shape[1]}x{img.shape[0]} @ {args.fps} fps",
        flush=True,
    )
    while True:
        timeout = max(0.0, min(0.05, next_send - time.monotonic())) if client else 0.05
        ready, _, _ = select.select([sock], [], [], timeout)
        if ready:
            try:
                data, addr = sock.recvfrom(2048)
            except OSError:
                data, addr = b"", ("", 0)
            if data == b"Bv":
                if client != addr:
                    print(f"fake drone: client {addr}", flush=True)
                client = addr
                next_send = 0.0
        now = time.monotonic()
        if client is not None and now >= next_send:
            for idx, chunk in enumerate(chunks):
                last = 1 if idx == len(chunks) - 1 else 0
                header = bytes([seq & 0xFF, last, idx & 0xFF, 2]) + b"TZH\x00"
                try:
                    sock.sendto(header + chunk, client)
                except OSError:
                    pass
            seq = (seq + 1) & 0xFF
            frames += 1
            next_send = now + interval
            if frames % 150 == 0:
                print(f"fake drone: sent {frames} frames", flush=True)


if __name__ == "__main__":
    main()
