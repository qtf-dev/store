"""Local registry for tracking packed projects across sessions."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

REGISTRY_ENV_VAR = "RENAMER_REGISTRY"
REGISTRY_SCHEMA_VERSION = 1


def default_registry_path() -> Path:
    """Return the path to the local project registry file."""
    override = os.environ.get(REGISTRY_ENV_VAR)
    if override:
        return Path(override).expanduser().resolve()
    return (Path.home() / ".renamer" / "projects.json").resolve()


@dataclass
class ProjectRecord:
    """Metadata stored locally for a packed project."""

    name: str
    source_dir: str
    output_dir: str
    suffix: str
    file_count: int
    updated_at: str
    manifest_path: str
    options: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "source_dir": self.source_dir,
            "output_dir": self.output_dir,
            "suffix": self.suffix,
            "file_count": self.file_count,
            "updated_at": self.updated_at,
            "manifest_path": self.manifest_path,
            "options": self.options,
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "ProjectRecord":
        return cls(
            name=str(raw["name"]),
            source_dir=str(raw["source_dir"]),
            output_dir=str(raw["output_dir"]),
            suffix=str(raw["suffix"]),
            file_count=int(raw.get("file_count", 0)),
            updated_at=str(raw.get("updated_at", "")),
            manifest_path=str(raw.get("manifest_path", "")),
            options=dict(raw.get("options", {})),
        )

    @property
    def output_exists(self) -> bool:
        return Path(self.output_dir).is_dir()

    @property
    def manifest_exists(self) -> bool:
        return bool(self.manifest_path) and Path(self.manifest_path).is_file()


class ProjectRegistry:
    """Persistent JSON registry of packed projects on the local host."""

    def __init__(self, registry_path: Optional[Path] = None) -> None:
        self.path = (registry_path or default_registry_path()).resolve()

    def load_all(self) -> Dict[str, ProjectRecord]:
        """Load all project records keyed by project name."""
        if not self.path.is_file():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

        if not isinstance(raw, dict):
            return {}
        projects_raw = raw.get("projects", {})
        if not isinstance(projects_raw, dict):
            return {}

        records: Dict[str, ProjectRecord] = {}
        for name, item in projects_raw.items():
            if isinstance(item, dict):
                try:
                    record = ProjectRecord.from_dict(item)
                    records[name] = record
                except (KeyError, ValueError, TypeError):
                    continue
        return records

    def _save_all(self, records: Dict[str, ProjectRecord]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": REGISTRY_SCHEMA_VERSION,
            "projects": {
                name: record.to_dict()
                for name, record in sorted(records.items(), key=lambda kv: kv[0].lower())
            },
        }
        tmp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.replace(tmp_path, self.path)

    def record_project(self, record: ProjectRecord) -> None:
        """Insert or update a packed project entry."""
        records = self.load_all()
        records[record.name] = record
        self._save_all(records)

    def get_project(self, name: str) -> Optional[ProjectRecord]:
        """Look up a project by exact name, falling back to case-insensitive match."""
        records = self.load_all()
        if name in records:
            return records[name]
        lowered = name.lower()
        for key, record in records.items():
            if key.lower() == lowered:
                return record
        return None

    def list_projects(self) -> List[ProjectRecord]:
        """Return all recorded projects ordered by most recently updated first."""
        records = list(self.load_all().values())
        records.sort(key=lambda item: (item.updated_at, item.name.lower()), reverse=True)
        return records

    def remove_project(self, name: str) -> bool:
        """Delete a project entry by name. Returns True if removed."""
        records = self.load_all()
        target_key: Optional[str] = None
        if name in records:
            target_key = name
        else:
            lowered = name.lower()
            for key in records:
                if key.lower() == lowered:
                    target_key = key
                    break
        if target_key is None:
            return False
        del records[target_key]
        self._save_all(records)
        return True

    def prune_missing(self) -> List[str]:
        """Remove records whose packed output directories no longer exist."""
        records = self.load_all()
        removed = [name for name, rec in records.items() if not rec.output_exists]
        if removed:
            for name in removed:
                del records[name]
            self._save_all(records)
        return removed
