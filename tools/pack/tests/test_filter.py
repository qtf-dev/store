"""Unit tests for filter and .gitignore matching."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from renamer.filter import (
    GitIgnoreMatcher,
    is_excluded,
    is_no_extension_file,
    should_process,
)


class TestFilter(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _touch(self, rel: str, content: str = "x") -> Path:
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def test_is_no_extension_file_preserves_dotfiles(self) -> None:
        makefile = self._touch("Makefile")
        dotfile = self._touch(".gitignore")
        env_file = self._touch(".env")
        c_file = self._touch("main.c")
        sub_dir = self.root / "src"
        sub_dir.mkdir()

        self.assertTrue(is_no_extension_file(makefile))
        self.assertFalse(is_no_extension_file(dotfile))
        self.assertFalse(is_no_extension_file(env_file))
        self.assertFalse(is_no_extension_file(c_file))
        self.assertFalse(is_no_extension_file(sub_dir))

    def test_should_process_skip_no_ext_and_includes(self) -> None:
        makefile = self._touch("Makefile")
        dotfile = self._touch(".clang-format")
        src_c = self._touch("src/app.c")
        src_h = self._touch("inc/app.h")

        self.assertFalse(should_process(makefile, skip_no_ext=True))
        self.assertTrue(should_process(dotfile, skip_no_ext=True))
        self.assertTrue(should_process(src_c, includes=["*.c", "*.h"]))
        self.assertTrue(should_process(src_h, includes=["*.c", "*.h"]))
        self.assertFalse(should_process(dotfile, includes=["*.c", "*.h"]))

    def test_is_excluded_supports_dir_only_and_relpath(self) -> None:
        build_dir = self.root / "build"
        build_dir.mkdir()
        build_file = self._touch("src/build")
        nested_tmp = self._touch("src/temp/a.txt")

        self.assertTrue(is_excluded(build_dir, self.root, ["build/"]))
        self.assertFalse(is_excluded(build_file, self.root, ["build/"]))
        self.assertTrue(is_excluded(nested_tmp, self.root, ["src/temp/*"]))

    def test_gitignore_matcher_rules(self) -> None:
        matcher = GitIgnoreMatcher.from_lines(
            [
                "# comment",
                "",
                "*.o",
                "build/",
                "/root_only.txt",
                "**/cache/*.tmp",
                "*.log",
                "!important.log",
            ]
        )

        self.assertTrue(matcher.is_ignored("src/main.o", is_dir=False))
        self.assertTrue(matcher.is_ignored("build", is_dir=True))
        self.assertFalse(matcher.is_ignored("build", is_dir=False))
        self.assertTrue(matcher.is_ignored("root_only.txt", is_dir=False))
        self.assertFalse(matcher.is_ignored("sub/root_only.txt", is_dir=False))
        self.assertTrue(matcher.is_ignored("a/b/cache/x.tmp", is_dir=False))
        self.assertTrue(matcher.is_ignored("debug.log", is_dir=False))
        self.assertFalse(matcher.is_ignored("important.log", is_dir=False))


if __name__ == "__main__":
    unittest.main()
