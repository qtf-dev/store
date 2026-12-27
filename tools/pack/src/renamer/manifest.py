"""Portable manifest generation, verification, and multi-project discovery."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Sequence, Tuple

MANIFEST_FILENAME = ".pack-manifest.json"
SCHEMA_VERSION = 1

_DISCOVERY_PRUNE_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "dist",
        "build",
    }
)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def compute_sha256(file_path: Path, chunk_size: int = 65536) -> str:
    """Compute hexadecimal SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def validate_relative_posix_path(rel_path: str) -> str:
    """Validate that a manifest path is strictly relative and free of traversal segments."""
    if not rel_path or rel_path.startswith("/") or rel_path.startswith("\\"):
        raise ValueError(f"Invalid manifest path (must be relative): {rel_path!r}")
    if ":" in rel_path.split("/", 1)[0]:
        raise ValueError(f"Invalid manifest path (drive prefix not allowed): {rel_path!r}")
    normalized = rel_path.replace("\\", "/")
    posix = PurePosixPath(normalized)
    if posix.is_absolute() or any(part in ("..", "") for part in posix.parts):
        raise ValueError(f"Invalid manifest path (traversal segment): {rel_path!r}")
    if posix.parts == (".",):
        raise ValueError(f"Invalid manifest path: {rel_path!r}")
    return posix.as_posix()


@dataclass(frozen=True)
class ManifestEntry:
    """Single file mapping recorded in a pack manifest."""

    source_rel: str
    packed_rel: str
    size: int
    sha256: str

    def to_dict(self) -> Dict[str, object]:
        return {
            "source_rel": self.source_rel,
            "packed_rel": self.packed_rel,
            "size": self.size,
            "sha256": self.sha256,
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, object]) -> "ManifestEntry":
        source_rel = validate_relative_posix_path(str(raw["source_rel"]))
        packed_rel = validate_relative_posix_path(str(raw["packed_rel"]))
        size = int(raw["size"])  # type: ignore[arg-type]
        if size < 0:
            raise ValueError(f"Negative file size in manifest for {source_rel!r}")
        sha256 = str(raw["sha256"]).lower()
        if len(sha256) != 64:
            raise ValueError(f"Invalid SHA-256 digest in manifest for {source_rel!r}")
        return cls(
            source_rel=source_rel,
            packed_rel=packed_rel,
            size=size,
            sha256=sha256,
        )


@dataclass
class PackManifest:
    """Metadata and file inventory for a packed project."""

    project: str
    suffix: str
    source_name: str
    created_at: str
    updated_at: str
    files: List[ManifestEntry] = field(default_factory=list)
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> Dict[str, object]:
        sorted_files = sorted(self.files, key=lambda item: item.source_rel)
        return {
            "schema_version": self.schema_version,
            "project": self.project,
            "suffix": self.suffix,
            "source_name": self.source_name,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "file_count": len(sorted_files),
            "files": [entry.to_dict() for entry in sorted_files],
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, object]) -> "PackManifest":
        schema_version = int(raw.get("schema_version", 0))  # type: ignore[arg-type]
        if schema_version != SCHEMA_VERSION:
            raise ValueError(f"Unsupported manifest schema_version: {schema_version}")

        project = str(raw["project"]).strip()
        if not project:
            raise ValueError("Manifest 'project' name cannot be empty.")
        suffix = str(raw["suffix"])
        source_name = str(raw.get("source_name", project))
        created_at = str(raw.get("created_at", ""))
        updated_at = str(raw.get("updated_at", created_at))

        raw_files = raw.get("files")
        if not isinstance(raw_files, list):
            raise ValueError("Manifest 'files' must be a list.")
        entries = [ManifestEntry.from_dict(item) for item in raw_files]

        return cls(
            schema_version=schema_version,
            project=project,
            suffix=suffix,
            source_name=source_name,
            created_at=created_at,
            updated_at=updated_at,
            files=entries,
        )

    def packed_rel_set(self) -> set[str]:
        return {entry.packed_rel for entry in self.files}

    def source_rel_set(self) -> set[str]:
        return {entry.source_rel for entry in self.files}


def manifest_path_for(directory: Path) -> Path:
    """Return the manifest file path inside a packed project directory."""
    return directory / MANIFEST_FILENAME


def save_manifest(manifest: PackManifest, directory: Path) -> Path:
    """Atomically write a PackManifest as deterministic UTF-8 JSON with LF endings."""
    directory.mkdir(parents=True, exist_ok=True)
    target = manifest_path_for(directory)
    tmp_path = directory / f".{MANIFEST_FILENAME}.tmp"
    payload = json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2) + "\n"
    with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(payload)
    os.replace(tmp_path, target)
    return target


def load_manifest(directory: Path) -> PackManifest:
    """Load and validate a PackManifest from a directory or direct manifest file path."""
    target = directory if directory.is_file() else manifest_path_for(directory)
    if not target.is_file():
        raise FileNotFoundError(f"Manifest not found: {target}")
    raw = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid manifest JSON object in {target}")
    return PackManifest.from_dict(raw)


def load_manifest_if_exists(directory: Path) -> Optional[PackManifest]:
    """Load a PackManifest if present, otherwise return None."""
    target = manifest_path_for(directory)
    if not target.is_file():
        return None
    return load_manifest(target)


def discover_manifests(
    root_dir: Path,
    max_depth: int = 4,
    prune_dirs: Sequence[str] = tuple(_DISCOVERY_PRUNE_DIRS),
) -> List[Tuple[Path, PackManifest]]:
    """Discover all packed projects containing .pack-manifest.json under root_dir."""
    root = root_dir.resolve()
    if not root.is_dir():
        return []

    direct = manifest_path_for(root)
    if direct.is_file():
        return [(root, load_manifest(direct))]

    prune_set = set(prune_dirs)
    discovered: List[Tuple[Path, PackManifest]] = []

    def _walk(current: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            children = sorted(current.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return

        for child in children:
            if not child.is_dir() or child.is_symlink():
                continue
            if child.name in prune_set:
                continue
            candidate = manifest_path_for(child)
            if candidate.is_file():
                try:
                    discovered.append((child, load_manifest(candidate)))
                except (OSError, ValueError, KeyError, json.JSONDecodeError):
                    continue
                # Do not descend into an already-discovered packed project
                continue
            _walk(child, depth + 1)

    _walk(root, 1)
    discovered.sort(key=lambda item: (item[1].project.lower(), str(item[0]).lower()))
    return discovered
