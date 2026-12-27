"""Core scanning, packing, unpacking, synchronization, and verification engine."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, List, Literal, Optional, Sequence, Tuple

from .filter import DEFAULT_IGNORED_DIRS, GitIgnoreMatcher, is_excluded, should_process
from .logger import get_logger
from .manifest import (
    MANIFEST_FILENAME,
    ManifestEntry,
    PackManifest,
    compute_sha256,
    load_manifest_if_exists,
    save_manifest,
    utc_now_iso,
)

PlanAction = Literal["copy", "skip", "delete"]
VerifyMode = Literal["packed", "unpacked"]

_PROTECTED_SYNC_ROOT_NAMES = frozenset(
    {
        ".git",
        ".gitignore",
        ".gitattributes",
        MANIFEST_FILENAME,
    }
)


@dataclass(frozen=True)
class PlanItem:
    """Single planned filesystem operation."""

    src: Optional[Path]
    dst: Path
    source_rel: str
    packed_rel: str
    action: PlanAction
    size: int = 0
    sha256: str = ""


@dataclass
class PackPlan:
    """Computed pack execution plan."""

    source_dir: Path
    output_dir: Path
    project: str
    suffix: str
    items: List[PlanItem] = field(default_factory=list)
    manifest_entries: List[ManifestEntry] = field(default_factory=list)
    existing_manifest: Optional[PackManifest] = None

    @property
    def copy_count(self) -> int:
        return sum(1 for item in self.items if item.action == "copy")

    @property
    def skip_count(self) -> int:
        return sum(1 for item in self.items if item.action == "skip")

    @property
    def delete_count(self) -> int:
        return sum(1 for item in self.items if item.action == "delete")

    @property
    def total_files(self) -> int:
        return len(self.manifest_entries)


@dataclass
class UnpackPlan:
    """Computed unpack execution plan."""

    packed_dir: Path
    output_dir: Path
    project: str
    suffix: str
    items: List[PlanItem] = field(default_factory=list)
    manifest: Optional[PackManifest] = None
    used_manifest: bool = False

    @property
    def copy_count(self) -> int:
        return sum(1 for item in self.items if item.action == "copy")

    @property
    def skip_count(self) -> int:
        return sum(1 for item in self.items if item.action == "skip")

    @property
    def delete_count(self) -> int:
        return sum(1 for item in self.items if item.action == "delete")


@dataclass(frozen=True)
class ExecutionStats:
    """Summary counters produced after executing a plan."""

    copied: int
    skipped: int
    deleted: int
    total_bytes: int


@dataclass(frozen=True)
class VerifyIssue:
    """Integrity mismatch discovered during verification."""

    rel_path: str
    kind: Literal["missing", "size_mismatch", "hash_mismatch", "extra"]
    detail: str


def validate_suffix(suffix: str) -> str:
    """Ensure a suffix is non-empty and cannot alter directory structure."""
    if not suffix:
        raise ValueError("Suffix cannot be empty.")
    if "/" in suffix or "\\" in suffix:
        raise ValueError(f"Suffix cannot contain path separators: {suffix!r}")
    if suffix in (".", ".."):
        raise ValueError(f"Invalid suffix: {suffix!r}")
    return suffix


def _is_inside(path: Path, ancestor: Path) -> bool:
    try:
        path.relative_to(ancestor)
        return True
    except ValueError:
        return False


def _scan_paths(
    current_dir: Path,
    source_dir: Path,
    recursive: bool,
    excludes: Optional[Sequence[str]],
    output_dir: Optional[Path] = None,
    gitignore: Optional[GitIgnoreMatcher] = None,
) -> Iterator[Path]:
    """Depth-first directory traversal with early pruning of excluded and output dirs."""
    children = sorted(current_dir.iterdir(), key=lambda p: p.name.lower())
    for path in children:
        # Early prune output directory when nested inside source_dir
        if output_dir is not None and (path == output_dir or _is_inside(path, output_dir)):
            continue

        if path.name == MANIFEST_FILENAME:
            continue

        if is_excluded(path, source_dir, excludes, gitignore=gitignore):
            continue

        yield path

        if recursive and path.is_dir() and not path.is_symlink():
            yield from _scan_paths(
                path,
                source_dir=source_dir,
                recursive=recursive,
                excludes=excludes,
                output_dir=output_dir,
                gitignore=gitignore,
            )


def _prune_empty_dirs(start_dir: Path, stop_root: Path) -> None:
    """Remove empty directories walking upward until stop_root (exclusive)."""
    current = start_dir
    while current != stop_root and _is_inside(current, stop_root):
        if current.name == ".git":
            break
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def _files_identical(target: Path, expected_size: int, expected_sha256: str) -> bool:
    """Check whether target exists with the exact expected size and SHA-256."""
    if not target.is_file():
        return False
    try:
        if target.stat().st_size != expected_size:
            return False
    except OSError:
        return False
    return compute_sha256(target) == expected_sha256


def generate_pack_plan(
    source_dir: Path,
    output_dir: Path,
    suffix: str,
    project: Optional[str] = None,
    recursive: bool = True,
    includes: Optional[Sequence[str]] = None,
    excludes: Optional[Sequence[str]] = None,
    skip_no_ext: bool = False,
    use_gitignore: bool = True,
    sync: bool = False,
    incremental: bool = True,
) -> PackPlan:
    """Scan source_dir and build a deterministic, incremental pack plan."""
    logger = get_logger()
    validate_suffix(suffix)

    src_root = source_dir.resolve()
    dst_root = output_dir.resolve()
    if not src_root.is_dir():
        raise FileNotFoundError(f"Source directory does not exist: {src_root}")
    if src_root == dst_root:
        raise ValueError("Source directory and output directory cannot be the same.")

    project_name = (project or src_root.name).strip()
    if not project_name:
        raise ValueError("Project name cannot be empty.")

    effective_excludes: List[str] = list(excludes or [])
    gitignore: Optional[GitIgnoreMatcher] = None
    if use_gitignore:
        for default_dir in DEFAULT_IGNORED_DIRS:
            if default_dir not in effective_excludes:
                effective_excludes.append(default_dir)
        gitignore = GitIgnoreMatcher.from_file(src_root / ".gitignore")
        if gitignore.has_rules:
            logger.debug("Loaded .gitignore rules from %s", src_root / ".gitignore")

    existing_manifest = load_manifest_if_exists(dst_root) if dst_root.is_dir() else None

    items: List[PlanItem] = []
    manifest_entries: List[ManifestEntry] = []
    planned_packed_rels: set[str] = set()

    for path in _scan_paths(
        src_root,
        source_dir=src_root,
        recursive=recursive,
        excludes=effective_excludes,
        output_dir=dst_root,
        gitignore=gitignore,
    ):
        if path == src_root:
            continue
        if not should_process(path, target_type="file", includes=includes, skip_no_ext=skip_no_ext):
            continue

        rel_path = path.relative_to(src_root)
        source_rel = rel_path.as_posix()
        packed_rel_path = rel_path.parent / f"{path.name}{suffix}"
        packed_rel = packed_rel_path.as_posix()
        target_path = dst_root / packed_rel_path

        size = path.stat().st_size
        digest = compute_sha256(path)

        manifest_entries.append(
            ManifestEntry(
                source_rel=source_rel,
                packed_rel=packed_rel,
                size=size,
                sha256=digest,
            )
        )
        planned_packed_rels.add(packed_rel)

        if incremental and _files_identical(target_path, size, digest):
            action: PlanAction = "skip"
        else:
            action = "copy"

        items.append(
            PlanItem(
                src=path,
                dst=target_path,
                source_rel=source_rel,
                packed_rel=packed_rel,
                action=action,
                size=size,
                sha256=digest,
            )
        )

    if sync and dst_root.is_dir():
        stale_candidates: List[Tuple[str, Path]] = []
        if existing_manifest is not None:
            for prev_entry in existing_manifest.files:
                if prev_entry.packed_rel not in planned_packed_rels:
                    candidate = dst_root / Path(prev_entry.packed_rel)
                    if candidate.is_file():
                        stale_candidates.append((prev_entry.packed_rel, candidate))
        else:
            for existing in _scan_paths(
                dst_root,
                source_dir=dst_root,
                recursive=True,
                excludes=[".git"],
            ):
                if not existing.is_file():
                    continue
                if existing.parent == dst_root and existing.name in _PROTECTED_SYNC_ROOT_NAMES:
                    continue
                rel_posix = existing.relative_to(dst_root).as_posix()
                if existing.name.endswith(suffix) and rel_posix not in planned_packed_rels:
                    stale_candidates.append((rel_posix, existing))

        for stale_rel, stale_path in sorted(stale_candidates, key=lambda pair: pair[0]):
            items.append(
                PlanItem(
                    src=None,
                    dst=stale_path,
                    source_rel="",
                    packed_rel=stale_rel,
                    action="delete",
                    size=stale_path.stat().st_size if stale_path.is_file() else 0,
                )
            )

    return PackPlan(
        source_dir=src_root,
        output_dir=dst_root,
        project=project_name,
        suffix=suffix,
        items=items,
        manifest_entries=manifest_entries,
        existing_manifest=existing_manifest,
    )


def execute_pack(
    plan: PackPlan,
    progress_callback: Optional[Callable[[PlanItem], None]] = None,
) -> Tuple[ExecutionStats, PackManifest]:
    """Execute a PackPlan, write .pack-manifest.json, and return stats and manifest."""
    logger = get_logger()
    plan.output_dir.mkdir(parents=True, exist_ok=True)

    copied = 0
    skipped = 0
    deleted = 0
    total_bytes = 0

    for item in plan.items:
        if item.action == "copy":
            assert item.src is not None
            item.dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item.src, item.dst)
            copied += 1
            total_bytes += item.size
            logger.debug("Copied %s -> %s", item.source_rel, item.packed_rel)
        elif item.action == "skip":
            skipped += 1
            logger.debug("Skipped unchanged %s", item.packed_rel)
        elif item.action == "delete":
            if item.dst.is_file():
                item.dst.unlink()
                _prune_empty_dirs(item.dst.parent, plan.output_dir)
                deleted += 1
                logger.debug("Deleted stale %s", item.packed_rel)

        if progress_callback is not None:
            progress_callback(item)

    now = utc_now_iso()
    created_at = (
        plan.existing_manifest.created_at
        if plan.existing_manifest is not None and plan.existing_manifest.created_at
        else now
    )
    manifest = PackManifest(
        project=plan.project,
        suffix=plan.suffix,
        source_name=plan.source_dir.name,
        created_at=created_at,
        updated_at=now,
        files=plan.manifest_entries,
    )
    save_manifest(manifest, plan.output_dir)

    return (
        ExecutionStats(
            copied=copied,
            skipped=skipped,
            deleted=deleted,
            total_bytes=total_bytes,
        ),
        manifest,
    )


def generate_unpack_plan(
    packed_dir: Path,
    output_dir: Path,
    suffix: Optional[str] = None,
    sync: bool = False,
    incremental: bool = True,
    verify_hash: bool = True,
) -> UnpackPlan:
    """Build an unpack plan using .pack-manifest.json or fallback suffix stripping."""
    src_root = packed_dir.resolve()
    dst_root = output_dir.resolve()

    if not src_root.is_dir():
        raise FileNotFoundError(f"Packed directory does not exist: {src_root}")
    if src_root == dst_root:
        raise ValueError("Packed directory and output directory cannot be the same.")

    manifest = load_manifest_if_exists(src_root)
    items: List[PlanItem] = []

    if manifest is not None:
        planned_source_rels: set[str] = set()
        for entry in sorted(manifest.files, key=lambda e: e.source_rel):
            packed_file = src_root / Path(entry.packed_rel)
            if not packed_file.is_file():
                raise FileNotFoundError(
                    f"Missing packed file listed in manifest: {entry.packed_rel}"
                )
            if verify_hash:
                actual_hash = compute_sha256(packed_file)
                if actual_hash != entry.sha256:
                    raise ValueError(
                        f"Integrity check failed for '{entry.packed_rel}': "
                        f"expected {entry.sha256[:12]}..., got {actual_hash[:12]}..."
                    )

            target_file = dst_root / Path(entry.source_rel)
            planned_source_rels.add(entry.source_rel)

            if incremental and _files_identical(target_file, entry.size, entry.sha256):
                action: PlanAction = "skip"
            else:
                action = "copy"

            items.append(
                PlanItem(
                    src=packed_file,
                    dst=target_file,
                    source_rel=entry.source_rel,
                    packed_rel=entry.packed_rel,
                    action=action,
                    size=entry.size,
                    sha256=entry.sha256,
                )
            )

        if sync and dst_root.is_dir():
            for existing in _scan_paths(
                dst_root,
                source_dir=dst_root,
                recursive=True,
                excludes=[".git"],
            ):
                if not existing.is_file():
                    continue
                rel_posix = existing.relative_to(dst_root).as_posix()
                if rel_posix not in planned_source_rels:
                    items.append(
                        PlanItem(
                            src=None,
                            dst=existing,
                            source_rel=rel_posix,
                            packed_rel="",
                            action="delete",
                            size=existing.stat().st_size,
                        )
                    )

        return UnpackPlan(
            packed_dir=src_root,
            output_dir=dst_root,
            project=manifest.project,
            suffix=manifest.suffix,
            items=items,
            manifest=manifest,
            used_manifest=True,
        )

    # Fallback mode when no .pack-manifest.json exists
    if not suffix:
        raise ValueError(
            f"No {MANIFEST_FILENAME} found in {src_root}. "
            "Provide --suffix to unpack without a manifest."
        )
    validate_suffix(suffix)

    planned_source_rels = set()
    for path in _scan_paths(
        src_root,
        source_dir=src_root,
        recursive=True,
        excludes=[".git"],
        output_dir=dst_root,
    ):
        if not path.is_file():
            continue
        if not path.name.endswith(suffix) or len(path.name) <= len(suffix):
            continue

        rel_path = path.relative_to(src_root)
        restored_name = path.name[: -len(suffix)]
        source_rel_path = rel_path.parent / restored_name
        source_rel = source_rel_path.as_posix()
        packed_rel = rel_path.as_posix()
        target_file = dst_root / source_rel_path

        size = path.stat().st_size
        digest = compute_sha256(path)
        planned_source_rels.add(source_rel)

        if incremental and _files_identical(target_file, size, digest):
            action = "skip"
        else:
            action = "copy"

        items.append(
            PlanItem(
                src=path,
                dst=target_file,
                source_rel=source_rel,
                packed_rel=packed_rel,
                action=action,
                size=size,
                sha256=digest,
            )
        )

    if sync and dst_root.is_dir():
        for existing in _scan_paths(
            dst_root,
            source_dir=dst_root,
            recursive=True,
            excludes=[".git"],
        ):
            if not existing.is_file():
                continue
            rel_posix = existing.relative_to(dst_root).as_posix()
            if rel_posix not in planned_source_rels:
                items.append(
                    PlanItem(
                        src=None,
                        dst=existing,
                        source_rel=rel_posix,
                        packed_rel="",
                        action="delete",
                        size=existing.stat().st_size,
                    )
                )

    return UnpackPlan(
        packed_dir=src_root,
        output_dir=dst_root,
        project=src_root.name,
        suffix=suffix,
        items=items,
        manifest=None,
        used_manifest=False,
    )


def execute_unpack(
    plan: UnpackPlan,
    progress_callback: Optional[Callable[[PlanItem], None]] = None,
) -> ExecutionStats:
    """Execute an UnpackPlan and return summary statistics."""
    logger = get_logger()
    plan.output_dir.mkdir(parents=True, exist_ok=True)

    copied = 0
    skipped = 0
    deleted = 0
    total_bytes = 0

    for item in plan.items:
        if item.action == "copy":
            assert item.src is not None
            item.dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item.src, item.dst)
            copied += 1
            total_bytes += item.size
            logger.debug("Restored %s -> %s", item.packed_rel, item.source_rel)
        elif item.action == "skip":
            skipped += 1
            logger.debug("Skipped unchanged %s", item.source_rel)
        elif item.action == "delete":
            if item.dst.is_file():
                item.dst.unlink()
                _prune_empty_dirs(item.dst.parent, plan.output_dir)
                deleted += 1
                logger.debug("Deleted stale %s", item.source_rel)

        if progress_callback is not None:
            progress_callback(item)

    return ExecutionStats(
        copied=copied,
        skipped=skipped,
        deleted=deleted,
        total_bytes=total_bytes,
    )


def verify_directory(
    target_dir: Path,
    manifest: PackManifest,
    mode: VerifyMode = "packed",
    check_extra: bool = False,
) -> List[VerifyIssue]:
    """Verify all files listed in a PackManifest against target_dir."""
    root = target_dir.resolve()
    issues: List[VerifyIssue] = []
    expected_rels: set[str] = set()

    for entry in sorted(manifest.files, key=lambda e: e.source_rel):
        rel = entry.packed_rel if mode == "packed" else entry.source_rel
        expected_rels.add(rel)
        candidate = root / Path(rel)
        if not candidate.is_file():
            issues.append(VerifyIssue(rel_path=rel, kind="missing", detail="File not found"))
            continue

        actual_size = candidate.stat().st_size
        if actual_size != entry.size:
            issues.append(
                VerifyIssue(
                    rel_path=rel,
                    kind="size_mismatch",
                    detail=f"Expected {entry.size} bytes, found {actual_size} bytes",
                )
            )
            continue

        actual_hash = compute_sha256(candidate)
        if actual_hash != entry.sha256:
            issues.append(
                VerifyIssue(
                    rel_path=rel,
                    kind="hash_mismatch",
                    detail=f"Expected {entry.sha256[:12]}..., found {actual_hash[:12]}...",
                )
            )

    if check_extra and root.is_dir():
        for existing in _scan_paths(
            root,
            source_dir=root,
            recursive=True,
            excludes=[".git"],
        ):
            if not existing.is_file():
                continue
            rel = existing.relative_to(root).as_posix()
            if rel not in expected_rels:
                issues.append(
                    VerifyIssue(
                        rel_path=rel,
                        kind="extra",
                        detail="Untracked file not present in manifest",
                    )
                )

    return issues


# ---------------------------------------------------------------------------
# Backwards-compatible v0.1 helpers
# ---------------------------------------------------------------------------


def generate_export_plan(
    source_dir: Path,
    output_dir: Path,
    suffix: str,
    recursive: bool = True,
    target_type: str = "file",
    includes: Optional[Sequence[str]] = None,
    excludes: Optional[Sequence[str]] = None,
    skip_no_ext: bool = False,
) -> List[Tuple[Path, Path]]:
    """Legacy helper retained for v0.1 callers."""
    validate_suffix(suffix)
    src_root = source_dir.resolve()
    dst_root = output_dir.resolve()
    plan: List[Tuple[Path, Path]] = []

    for path in _scan_paths(
        src_root,
        source_dir=src_root,
        recursive=recursive,
        excludes=excludes,
        output_dir=dst_root,
    ):
        if path == src_root:
            continue
        if should_process(path, target_type, includes, skip_no_ext):
            rel_path = path.relative_to(src_root)
            target_path = dst_root / rel_path.parent / f"{path.name}{suffix}"
            plan.append((path, target_path))

    return plan


def execute_export(plan: List[Tuple[Path, Path]]) -> None:
    """Legacy export executor with safe directory handling."""
    for src_p, dst_p in plan:
        if src_p.is_dir():
            dst_p.mkdir(parents=True, exist_ok=True)
        else:
            dst_p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_p, dst_p)
