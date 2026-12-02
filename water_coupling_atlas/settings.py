"""Runtime settings, read from the environment once at import.

Every setting has a working default, so `python -m water_coupling_atlas` runs with no
configuration at all. Set the environment variables below to change them.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name)
    return Path(raw).expanduser().resolve() if raw else default


@dataclass(frozen=True)
class Settings:
    # Where the shared USGS series cache and saved studies live. Gitignored.
    data_dir: Path = field(
        default_factory=lambda: _env_path("ATLAS_DATA_DIR", REPO_DIR / "data")
    )
    host: str = field(default_factory=lambda: os.environ.get("ATLAS_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.environ.get("ATLAS_PORT", "8765")))
    # Optional. A free key from https://api.waterdata.usgs.gov/signup/ raises the
    # USGS rate limit above the 1,000 requests per hour allowed without one.
    usgs_api_key: str | None = field(default_factory=lambda: os.environ.get("USGS_API_KEY") or None)

    @property
    def static_dir(self) -> Path:
        return PACKAGE_DIR / "static"


settings = Settings()
