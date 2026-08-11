import fnmatch
from pathlib import Path
from typing import List, Optional


def is_excluded(path: Path, source_dir: Path, excludes: Optional[List[str]]) -> bool:
    """[遍历拦截] 检查路径本身是否触发黑名单，触发则整枝跳过"""
    if not excludes:
        return False

    # 支持匹配文件名 (如 .git, *.exe) 或相对路径 (如 src/temp)
    name = path.name
    rel_path = path.relative_to(source_dir).as_posix()

    for pat in excludes:
        if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel_path, pat):
            return True
            
    return False


def should_process(
    path: Path,
    target_type: str,
    includes: Optional[List[str]] = None,
    skip_no_ext: bool = False,
) -> bool:
    """[属性校验] 检查文件/文件夹特征是否满足处理条件"""
    if target_type == "file" and not path.is_file():
        return False
    if target_type == "dir" and not path.is_dir():
        return False

    # 核心新特性：跳过无扩展名的文件 (如 Makefile, Dockerfile)
    if skip_no_ext and path.is_file() and not path.suffix:
        return False

    if includes:
        if not any(fnmatch.fnmatch(path.name, pat) for pat in includes):
            return False

    return True