"""Project configuration loader (pack.toml / .pack.toml)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

CONFIG_FILENAMES = ("pack.toml", ".pack.toml")


@dataclass
class PackConfig:
    """Declarative defaults loaded from a project's pack.toml file."""

    project: Optional[str] = None
    output: Optional[str] = None
    suffix: Optional[str] = None
    recursive: Optional[bool] = None
    include: List[str] = field(default_factory=list)
    exclude: List[str] = field(default_factory=list)
    skip_no_ext: Optional[bool] = None
    use_gitignore: Optional[bool] = None
    sync: Optional[bool] = None
    into_subdir: Optional[bool] = None
    source_path: Optional[Path] = None


def find_config_file(directory: Path) -> Optional[Path]:
    """Return pack.toml or .pack.toml inside directory if it exists."""
    for name in CONFIG_FILENAMES:
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def load_pack_config(config_path: Path) -> PackConfig:
    """Parse a TOML configuration file into a PackConfig instance."""
    if not config_path.is_file():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    section = raw.get("pack", raw)
    if not isinstance(section, dict):
        raise ValueError(f"Invalid [pack] section in {config_path}")

    def _str_list(key: str) -> List[str]:
        value = section.get(key)
        if value is None:
            return []
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"Config field '{key}' must be a list of strings.")
        return list(value)

    def _opt_str(key: str) -> Optional[str]:
        value = section.get(key)
        if value is None:
            return None
        return str(value)

    def _opt_bool(key: str) -> Optional[bool]:
        value = section.get(key)
        if value is None:
            return None
        if not isinstance(value, bool):
            raise ValueError(f"Config field '{key}' must be a boolean.")
        return value

    return PackConfig(
        project=_opt_str("project"),
        output=_opt_str("output"),
        suffix=_opt_str("suffix"),
        recursive=_opt_bool("recursive"),
        include=_str_list("include"),
        exclude=_str_list("exclude"),
        skip_no_ext=_opt_bool("skip_no_ext"),
        use_gitignore=_opt_bool("use_gitignore"),
        sync=_opt_bool("sync"),
        into_subdir=_opt_bool("into_subdir"),
        source_path=config_path.resolve(),
    )
