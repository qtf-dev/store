"""Path filtering, glob matching, and .gitignore rule evaluation."""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence

DEFAULT_IGNORED_DIRS = frozenset({".git"})


@dataclass(frozen=True)
class GitIgnoreRule:
    """Compiled representation of a single .gitignore pattern."""

    raw: str
    regex: re.Pattern[str]
    negated: bool
    dir_only: bool
    match_full_path: bool


def _glob_to_regex(pattern: str) -> str:
    """Convert a gitignore-style glob pattern to a regex fragment."""
    i = 0
    n = len(pattern)
    parts: List[str] = []

    while i < n:
        ch = pattern[i]
        if ch == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                if i + 2 < n and pattern[i + 2] == "/":
                    parts.append("(?:.*/)?")
                    i += 3
                else:
                    parts.append(".*")
                    i += 2
            else:
                parts.append("[^/]*")
                i += 1
        elif ch == "?":
            parts.append("[^/]")
            i += 1
        elif ch == "[":
            j = i + 1
            if j < n and pattern[j] in ("!", "^"):
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:
                parts.append(re.escape(ch))
                i += 1
            else:
                content = pattern[i + 1 : j]
                if content.startswith("!"):
                    content = "^" + content[1:]
                parts.append(f"[{content}]")
                i = j + 1
        else:
            parts.append(re.escape(ch))
            i += 1

    return "".join(parts)


def _compile_gitignore_line(line: str) -> Optional[GitIgnoreRule]:
    """Parse one line from a .gitignore file into a compiled rule."""
    stripped = line.rstrip("\r\n")
    if not stripped or stripped.startswith("#"):
        return None

    # Ignore trailing unescaped spaces
    stripped = stripped.rstrip(" ")
    if not stripped:
        return None

    negated = False
    if stripped.startswith("!"):
        negated = True
        stripped = stripped[1:]
    elif stripped.startswith(r"\#") or stripped.startswith(r"\!"):
        stripped = stripped[1:]

    if not stripped:
        return None

    dir_only = stripped.endswith("/")
    if dir_only:
        stripped = stripped.rstrip("/")
        if not stripped:
            return None

    anchored = stripped.startswith("/")
    if anchored:
        stripped = stripped.lstrip("/")

    match_full_path = anchored or ("/" in stripped)
    regex_body = _glob_to_regex(stripped)
    if match_full_path:
        regex = re.compile(f"^{regex_body}$")
    else:
        regex = re.compile(f"^{regex_body}$")

    return GitIgnoreRule(
        raw=line,
        regex=regex,
        negated=negated,
        dir_only=dir_only,
        match_full_path=match_full_path,
    )


class GitIgnoreMatcher:
    """Evaluates .gitignore rules relative to a project root directory."""

    def __init__(self, rules: Sequence[GitIgnoreRule]) -> None:
        self._rules = list(rules)

    @classmethod
    def from_file(cls, gitignore_path: Path) -> "GitIgnoreMatcher":
        """Load rules from a .gitignore file if present."""
        if not gitignore_path.is_file():
            return cls([])
        lines = gitignore_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return cls.from_lines(lines)

    @classmethod
    def from_lines(cls, lines: Sequence[str]) -> "GitIgnoreMatcher":
        """Compile rules from an iterable of gitignore lines."""
        rules: List[GitIgnoreRule] = []
        for line in lines:
            rule = _compile_gitignore_line(line)
            if rule is not None:
                rules.append(rule)
        return cls(rules)

    @property
    def has_rules(self) -> bool:
        return bool(self._rules)

    def is_ignored(self, rel_posix: str, is_dir: bool) -> bool:
        """Return True if the relative POSIX path is ignored by the rule set."""
        if not self._rules:
            return False

        name = rel_posix.rsplit("/", 1)[-1]
        ignored = False
        for rule in self._rules:
            if rule.dir_only and not is_dir:
                continue
            target = rel_posix if rule.match_full_path else name
            if rule.regex.match(target):
                ignored = not rule.negated
        return ignored


def is_no_extension_file(path: Path) -> bool:
    """Return True for files without an extension (excluding dotfiles such as .gitignore)."""
    if not path.is_file():
        return False
    if path.name.startswith("."):
        return False
    return not path.suffix


def is_excluded(
    path: Path,
    source_dir: Path,
    excludes: Optional[Sequence[str]],
    gitignore: Optional[GitIgnoreMatcher] = None,
) -> bool:
    """Check whether a path should be excluded (and pruned if it is a directory)."""
    name = path.name
    rel_path = path.relative_to(source_dir).as_posix()
    is_dir = path.is_dir()

    if excludes:
        for pat in excludes:
            normalized = pat.strip().replace("\\", "/")
            if not normalized:
                continue
            dir_only = normalized.endswith("/")
            if dir_only:
                if not is_dir:
                    continue
                normalized = normalized.rstrip("/")
            if fnmatch.fnmatchcase(name, normalized) or fnmatch.fnmatchcase(
                rel_path, normalized
            ):
                return True
            # Fallback to platform fnmatch for Windows case-insensitive convenience
            if fnmatch.fnmatch(name, normalized) or fnmatch.fnmatch(
                rel_path, normalized
            ):
                return True

    if gitignore is not None and gitignore.is_ignored(rel_path, is_dir=is_dir):
        return True

    return False


def should_process(
    path: Path,
    target_type: str = "file",
    includes: Optional[Sequence[str]] = None,
    skip_no_ext: bool = False,
) -> bool:
    """Check whether a scanned path satisfies target type, extension, and whitelist filters."""
    if target_type == "file" and not path.is_file():
        return False
    if target_type == "dir" and not path.is_dir():
        return False
    if target_type not in ("file", "dir", "both"):
        raise ValueError(f"Unsupported target_type: {target_type}")

    if skip_no_ext and is_no_extension_file(path):
        return False

    if includes:
        if not any(
            fnmatch.fnmatch(path.name, pat) or fnmatch.fnmatch(path.as_posix(), pat)
            for pat in includes
        ):
            return False

    return True
