"""Studies on disk: one folder each, the definition as JSON, the build as Parquet.

    data/studies/<id>/study.json        the definition (the source of truth)
    data/studies/<id>/sites.parquet     qualifying sites, with location and per-variable record
    data/studies/<id>/daily.parquet     each site's daily value per variable
    data/studies/<id>/codes.parquet     each code's daily value, where a variable combines codes
    data/studies/<id>/quality.parquet   per site and variable: values kept, flagged, dropped
    data/studies/<id>/results.parquet   every metric per period, site, ordering and lag
    data/studies/<id>/build.json        provenance; written last, so it marks a whole build

Every file is written to a temporary name and then renamed, so a crash never leaves a
half-written file. Deleting a study moves its folder to ``data/studies/.trash/``.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from .model import Study, StudyIn

ARTIFACTS = ("sites", "daily", "quality", "results", "codes")
# Artifacts added after the first builds: a study built before one existed reads it empty.
OPTIONAL = {"codes": ["site_id", "variable", "code", "time", "value"]}


class StudyNotFound(KeyError):
    pass


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return (s[:40].rstrip("-") or "study") + "-" + secrets.token_hex(2)


def _write_text(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class StudyStore:
    def __init__(self, root: Path):
        self.root = root
        self._lock = threading.RLock()
        self._frames: dict[tuple[str, str, str], pd.DataFrame] = {}  # (id, build, artifact)

    # -- definitions -----------------------------------------------------------------------
    def folder(self, study_id: str) -> Path:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", study_id):
            raise StudyNotFound(study_id)  # never let an id reach the file system unchecked
        return self.root / study_id

    def list(self) -> list[Study]:
        if not self.root.exists():
            return []
        out = []
        for path in sorted(self.root.glob("*/study.json")):
            try:
                out.append(Study.model_validate_json(path.read_text(encoding="utf-8")))
            except ValueError:
                continue  # a hand-edited, broken file: skip it rather than fail the list
        return sorted(out, key=lambda s: s.updated, reverse=True)

    def get(self, study_id: str) -> Study:
        path = self.folder(study_id) / "study.json"
        if not path.exists():
            raise StudyNotFound(study_id)
        return Study.model_validate_json(path.read_text(encoding="utf-8"))

    def _save(self, study: Study) -> Study:
        folder = self.folder(study.id)
        folder.mkdir(parents=True, exist_ok=True)
        _write_text(folder / "study.json", study.model_dump_json(indent=2))
        return study

    def create(self, body: StudyIn, *, template: str | None = None) -> Study:
        now = datetime.now(UTC)
        with self._lock:
            study_id = _slug(body.name)
            while (self.root / study_id).exists():
                study_id = _slug(body.name)
            study = Study(
                **body.model_dump(), id=study_id, template=template, created=now, updated=now
            )
            return self._save(study)

    def update(self, study_id: str, body: StudyIn) -> Study:
        with self._lock:
            old = self.get(study_id)
            study = Study(
                **body.model_dump(),
                id=old.id,
                template=old.template,
                created=old.created,
                updated=datetime.now(UTC),
            )
            return self._save(study)

    def duplicate(self, study_id: str) -> Study:
        old = self.get(study_id)
        body = StudyIn(**old.model_dump(exclude={"id", "template", "created", "updated"}))
        body.name = f"{old.name} (copy)"[:120]
        return self.create(body, template=old.template)

    def delete(self, study_id: str) -> Path:
        """Move the study to the trash folder; returns where it went."""
        with self._lock:
            folder = self.folder(study_id)
            if not folder.exists():
                raise StudyNotFound(study_id)
            trash = self.root / ".trash"
            trash.mkdir(parents=True, exist_ok=True)
            target = trash / f"{study_id}-{datetime.now(UTC):%Y%m%dT%H%M%S}"
            shutil.move(str(folder), str(target))
            self._frames = {k: v for k, v in self._frames.items() if k[0] != study_id}
            return target

    # -- builds ------------------------------------------------------------------------------
    def save_build(self, study_id: str, frames: dict[str, pd.DataFrame], info: dict) -> None:
        folder = self.folder(study_id)
        folder.mkdir(parents=True, exist_ok=True)
        with self._lock:
            (folder / "build.json").unlink(missing_ok=True)  # incomplete until rewritten
            for name in ARTIFACTS:
                if name not in frames:
                    continue
                tmp = folder / f"{name}.parquet.tmp"
                frames[name].to_parquet(tmp, index=False)
                os.replace(tmp, folder / f"{name}.parquet")
            _write_text(folder / "build.json", json.dumps(info, indent=2, default=str))
            self._frames = {k: v for k, v in self._frames.items() if k[0] != study_id}

    def build_info(self, study_id: str) -> dict | None:
        path = self.folder(study_id) / "build.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def frame(self, study_id: str, name: str) -> pd.DataFrame:
        """A build artifact, kept in memory after the first read (it doesn't change until
        the next build)."""
        if name not in ARTIFACTS:
            raise ValueError(name)
        info = self.build_info(study_id)
        if info is None:
            raise StudyNotFound(f"{study_id} has not been built")
        k = (study_id, info["build_id"], name)
        with self._lock:
            if k not in self._frames:
                if len(self._frames) > 16:
                    self._frames.pop(next(iter(self._frames)))
                path = self.folder(study_id) / f"{name}.parquet"
                if not path.exists() and name in OPTIONAL:
                    self._frames[k] = pd.DataFrame(columns=OPTIONAL[name])
                else:
                    self._frames[k] = pd.read_parquet(path)
            return self._frames[k]
