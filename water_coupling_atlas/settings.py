"""Runtime settings, read from the environment once at import.

Every setting has a working default, so `python -m water_coupling_atlas` runs with no
configuration at all. Set the environment variables below to change them, either in the
shell or in a `.env` file next to README.md (one `NAME=value` per line; gitignored).
Variables already set in the shell win over the file.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent


def load_env_file(path: Path) -> dict[str, str]:
    """Read ``NAME=value`` lines (``#`` comments, optional quotes) into os.environ
    without overriding anything already set. Returns what the file defined."""
    if not path.is_file():
        return {}
    found = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        found[name] = value
        os.environ.setdefault(name, value)
    return found


load_env_file(REPO_DIR / ".env")


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name)
    return Path(raw).expanduser().resolve() if raw else default


@dataclass(frozen=True)
class Settings:
    # Where the shared USGS series cache and saved studies live. Gitignored.
    data_dir: Path = field(default_factory=lambda: _env_path("ATLAS_DATA_DIR", REPO_DIR / "data"))
    host: str = field(default_factory=lambda: os.environ.get("ATLAS_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.environ.get("ATLAS_PORT", "8765")))
    # Optional but recommended. A free key from https://api.waterdata.usgs.gov/signup/
    # raises the USGS limit to 1,000 requests per hour; without one the hourly limit per
    # network is lower (USGS doesn't publish it; we were stopped after ~140 in Dec 2026).
    usgs_api_key: str | None = field(default_factory=lambda: os.environ.get("USGS_API_KEY") or None)
    # Processes used to analyse a study (default: CPUs - 1, at most 8).
    build_workers: int | None = field(
        default_factory=lambda: (
            int(os.environ["ATLAS_WORKERS"]) if os.environ.get("ATLAS_WORKERS") else None
        )
    )

    @property
    def static_dir(self) -> Path:
        return PACKAGE_DIR / "static"


settings = Settings()
