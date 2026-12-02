"""Start the app: `python -m water_coupling_atlas`.

Runs the server on http://127.0.0.1:8765 and opens it in your browser.
"""

from __future__ import annotations

import argparse
import threading
import webbrowser

import uvicorn

from .settings import settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m water_coupling_atlas", description=__doc__)
    parser.add_argument("--host", default=settings.host, help="address to listen on")
    parser.add_argument("--port", type=int, default=settings.port, help="port to listen on")
    parser.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    parser.add_argument(
        "--reload", action="store_true", help="restart when code changes (development)"
    )
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}/"
    print(f"Water Coupling Atlas running at {url}  (Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(1.2, webbrowser.open, args=(url,)).start()

    uvicorn.run(
        "water_coupling_atlas.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )


if __name__ == "__main__":
    main()
