"""Per-project storage: one folder per analysis holding the DuckDB database and JSON artifacts."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import get_settings


@dataclass(frozen=True)
class Project:
    id: str
    root: Path

    @property
    def db_path(self) -> Path:
        return self.root / "project.duckdb"

    @property
    def source_dir(self) -> Path:
        return self.root / "source"

    @property
    def work_dir(self) -> Path:
        """Working copies made while reading (UTF-8 copies of CSV files). Kept out of source/, which holds only the
        user's own files: anything there is read as data on the next analysis."""
        d = self.root / "work"
        d.mkdir(exist_ok=True)
        return d

    def artifact_path(self, name: str) -> Path:
        return self.root / f"{name}.json"

    def save(self, name: str, data: Any) -> Path:
        path = self.artifact_path(name)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return path

    def load(self, name: str) -> Any:
        return json.loads(self.artifact_path(name).read_text(encoding="utf-8"))

    def has(self, name: str) -> bool:
        return self.artifact_path(name).exists()


def projects_dir() -> Path:
    return get_settings().data_dir / "projects"


def create_project() -> Project:
    pid = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    root = projects_dir() / pid
    (root / "source").mkdir(parents=True)
    return Project(pid, root)


def open_project(pid: str) -> Project:
    root = projects_dir() / pid
    if not root.is_dir():
        raise FileNotFoundError(f"project not found: {pid}")
    return Project(pid, root)
