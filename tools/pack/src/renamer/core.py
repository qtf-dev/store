import shutil
from pathlib import Path
from typing import Iterator, List, Optional, Tuple

from .filter import is_excluded, should_process


def _scan_paths(
    current_dir: Path,
    source_dir: Path,
    recursive: bool,
    excludes: Optional[List[str]],
) -> Iterator[Path]:
    """高性能递归遍历：遇到被排除的文件夹直接剪枝，不再深度扫描"""
    for path in current_dir.iterdir():
        # 如果当前路径被排除，直接跳过 (如果是文件夹，则等同于剪枝跳过其内部所有文件)
        if is_excluded(path, source_dir, excludes):
            continue

        yield path

        # 如果是文件夹且允许递归，才进入深层扫描
        if recursive and path.is_dir():
            yield from _scan_paths(path, source_dir, recursive, excludes)


def generate_export_plan(
    source_dir: Path,
    output_dir: Path,
    suffix: str,
    recursive: bool = True,
    target_type: str = "file",
    includes: Optional[List[str]] = None,
    excludes: Optional[List[str]] = None,
    skip_no_ext: bool = False,
) -> List[Tuple[Path, Path]]:
    """扫描源目录，计算并生成导出文件的路径映射表"""
    plan = []

    for path in _scan_paths(source_dir, source_dir, recursive, excludes):
        # 防御机制：不处理根目录自身，且避免循环套娃扫描输出目录
        if path == source_dir or path.is_relative_to(output_dir):
            continue

        if should_process(path, target_type, includes, skip_no_ext):
            rel_path = path.relative_to(source_dir)
            new_filename = f"{path.name}{suffix}"
            target_path = output_dir / rel_path.parent / new_filename
            plan.append((path, target_path))

    return plan


def execute_export(plan: List[Tuple[Path, Path]]) -> None:
    """原子化执行文件复制导出"""
    for src_p, dst_p in plan:
        dst_p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_p, dst_p)