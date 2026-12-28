from __future__ import annotations

import uvicorn

from kestrel_e88.config import Settings
from kestrel_e88.web.app import app


def main() -> None:
    settings = Settings.load()
    # MJPEG responses are endless streams; cap graceful shutdown so Ctrl+C /
    # SIGTERM still exits promptly while browser tabs hold those streams open.
    uvicorn.run(
        app,
        host=settings.web_host,
        port=settings.web_port,
        timeout_graceful_shutdown=3,
    )


if __name__ == "__main__":
    main()
