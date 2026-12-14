"""Start the app: `python -m water_coupling_atlas`.

Runs the server on http://127.0.0.1:8765 and opens it in your browser.
"""

from __future__ import annotations

import argparse
import socket
import sys
import threading
import webbrowser

import uvicorn

from .settings import settings


def port_free(host: str, port: int) -> bool:
    """Can the server listen there? (Not if the app, or anything else, already is.)"""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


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
    if not port_free(args.host, args.port):
        print(
            f"Port {args.port} is already in use. If the Atlas is already running, open {url}\n"
            f"To start another copy: python -m water_coupling_atlas --port {args.port + 1}",
            file=sys.stderr,
        )
        sys.exit(1)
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
