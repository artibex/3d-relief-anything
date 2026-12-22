"""Start the web interface with the fake engine and export, for browser checks.

Usage: ``python tests/web/fake_server.py --port 8765 --data-dir DIR``. Only
tests use this; the real command is ``relief-anything serve``.
"""
from __future__ import annotations

import argparse  # port and folder
import sys  # import path of the fakes
from pathlib import Path  # data folder

import uvicorn  # web server

sys.path.insert(0, str(Path(__file__).parent / "fakes"))

from relief_anything.build import Backends  # noqa: E402 - after the path set-up
from relief_anything.web.app import create_app  # noqa: E402
from relief_anything.web.settings import Settings  # noqa: E402


def main() -> None:
    """Run the server until it is stopped.

    Returns:
        Nothing.
    """
    parser = argparse.ArgumentParser(description="web interface with fakes")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, required=True)
    # Both options come from the caller.
    arguments = parser.parse_args()
    # Browser checks click quickly, so the rate limit is generous here.
    settings = Settings(data_dir=arguments.data_dir, rate_per_minute=1000)
    app = create_app(settings, Backends("fake_engine", "fake_export"))
    uvicorn.run(app, host="127.0.0.1", port=arguments.port, log_level="warning")


if __name__ == "__main__":
    # Blocks until terminated.
    main()
