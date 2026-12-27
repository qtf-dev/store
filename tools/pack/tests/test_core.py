"""Unit tests for core pack, unpack, sync, manifest, and verify flows."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from renamer.core import (
    execute_export,
    execute_pack,
    execute_unpack,
    generate_export_plan,
    generate_pack_plan,
    generate_unpack_plan,
    verify_directory,
)
from renamer.manifest import (
    MANIFEST_FILENAME,
    discover_manifests,
    load_manifest,
    validate_relative_posix_path,
)


class TestCorePackUnpack(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.src = self.base / "demo_proj"
        self.packed = self.base / "packed_proj"
        self.restored = self.base / "restored_proj"
        self.src.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, root: Path, rel: str, data: bytes | str) -> Path:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            target.write_bytes(data)
        else:
            target.write_text(data, encoding="utf-8", newline="\n")
        return target

    def test_pack_unpack_roundtrip_including_existing_suffix_and_binary(self) -> None:
        self._write(self.src, "src/main.c", "int main(void)\n{\n    return 0;\n}\n")
        self._write(self.src, "inc/config.h", "#define VERSION 1\n")
        self._write(self.src, "notes.bak", "original bak content\n")
        self._write(self.src, "assets/data.bin", b"\x00\x01\x02\xff\xfe\x10")
        self._write(self.src, ".gitignore", "build/\n*.o\n")
        self._write(self.src, "build/app.o", b"ignored object")
        self._write(self.src, ".git/HEAD", "ref: refs/heads/main\n")

        pack_plan = generate_pack_plan(
            source_dir=self.src,
            output_dir=self.packed,
            suffix=".bak",
            use_gitignore=True,
        )
        stats, manifest = execute_pack(pack_plan)

        self.assertEqual(stats.copied, 5)
        self.assertEqual(stats.skipped, 0)
        self.assertEqual(manifest.project, "demo_proj")
        self.assertTrue((self.packed / MANIFEST_FILENAME).is_file())
        self.assertTrue((self.packed / "notes.bak.bak").is_file())
        self.assertFalse((self.packed / "build").exists())
        self.assertFalse((self.packed / ".git").exists())

        # Packed verification passes
        self.assertEqual(verify_directory(self.packed, manifest, mode="packed"), [])

        # Unpack restores original names accurately (including notes.bak)
        unpack_plan = generate_unpack_plan(
            packed_dir=self.packed,
            output_dir=self.restored,
            verify_hash=True,
        )
        self.assertTrue(unpack_plan.used_manifest)
        u_stats = execute_unpack(unpack_plan)
        self.assertEqual(u_stats.copied, 5)
        self.assertEqual(
            (self.restored / "notes.bak").read_text(encoding="utf-8"),
            "original bak content\n",
        )
        self.assertEqual(
            (self.restored / "assets/data.bin").read_bytes(),
            b"\x00\x01\x02\xff\xfe\x10",
        )
        self.assertEqual(verify_directory(self.restored, manifest, mode="unpacked"), [])

    def test_incremental_skip_and_sync_delete_preserves_git(self) -> None:
        f1 = self._write(self.src, "a.c", "v1\n")
        f2 = self._write(self.src, "sub/b.c", "b1\n")

        # Put a .git directory inside packed output to ensure --sync never touches it
        git_head = self._write(self.packed, ".git/HEAD", "ref: refs/heads/main\n")

        plan1 = generate_pack_plan(self.src, self.packed, ".bak", sync=True)
        stats1, _ = execute_pack(plan1)
        self.assertEqual(stats1.copied, 2)

        # Re-run unchanged -> all skipped
        plan2 = generate_pack_plan(self.src, self.packed, ".bak", sync=True)
        stats2, _ = execute_pack(plan2)
        self.assertEqual(stats2.copied, 0)
        self.assertEqual(stats2.skipped, 2)
        self.assertEqual(stats2.deleted, 0)

        # Modify f1 and delete f2 -> 1 copied, 0 skipped, 1 deleted; empty subdir pruned
        f1.write_text("v2\n", encoding="utf-8")
        f2.unlink()
        plan3 = generate_pack_plan(self.src, self.packed, ".bak", sync=True)
        stats3, manifest3 = execute_pack(plan3)
        self.assertEqual(stats3.copied, 1)
        self.assertEqual(stats3.deleted, 1)
        self.assertFalse((self.packed / "sub" / "b.c.bak").exists())
        self.assertFalse((self.packed / "sub").exists())
        self.assertTrue(git_head.is_file())
        self.assertEqual(len(manifest3.files), 1)

    def test_nested_output_dir_is_pruned(self) -> None:
        self._write(self.src, "main.c", "int x = 1;\n")
        nested_out = self.src / "packed_inside"

        plan = generate_pack_plan(self.src, nested_out, ".bak", use_gitignore=False)
        stats, _ = execute_pack(plan)
        self.assertEqual(stats.copied, 1)
        self.assertTrue((nested_out / "main.c.bak").is_file())

        # Second run still skips nested_out cleanly
        plan2 = generate_pack_plan(self.src, nested_out, ".bak", use_gitignore=False)
        self.assertEqual(plan2.total_files, 1)

    def test_verify_and_unpack_detect_corruption(self) -> None:
        self._write(self.src, "main.c", "original\n")
        plan = generate_pack_plan(self.src, self.packed, ".bak")
        _, manifest = execute_pack(plan)

        # Same-size tampering -> hash_mismatch
        (self.packed / "main.c.bak").write_text(
            "tampered\n", encoding="utf-8", newline="\n"
        )
        issues = verify_directory(self.packed, manifest, mode="packed")
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].kind, "hash_mismatch")

        with self.assertRaises(ValueError):
            generate_unpack_plan(self.packed, self.restored, verify_hash=True)

        # Different-size tampering -> size_mismatch
        (self.packed / "main.c.bak").write_text(
            "tampered_longer\n", encoding="utf-8", newline="\n"
        )
        issues_size = verify_directory(self.packed, manifest, mode="packed")
        self.assertEqual(len(issues_size), 1)
        self.assertEqual(issues_size[0].kind, "size_mismatch")

        # Extra untracked file detection
        self._write(self.packed, "stray.txt", "extra")
        issues_extra = verify_directory(
            self.packed, manifest, mode="packed", check_extra=True
        )
        self.assertTrue(any(i.kind == "extra" for i in issues_extra))

    def test_fallback_unpack_without_manifest(self) -> None:
        self._write(self.packed, "dir/file.py.bak", "print('ok')\n")
        self._write(self.packed, "README.md", "untouched\n")

        plan = generate_unpack_plan(self.packed, self.restored, suffix=".bak")
        self.assertFalse(plan.used_manifest)
        stats = execute_unpack(plan)
        self.assertEqual(stats.copied, 1)
        self.assertEqual(
            (self.restored / "dir/file.py").read_text(encoding="utf-8"),
            "print('ok')\n",
        )

    def test_manifest_path_traversal_rejected(self) -> None:
        with self.assertRaises(ValueError):
            validate_relative_posix_path("../escape.txt")
        with self.assertRaises(ValueError):
            validate_relative_posix_path("/abs/path.txt")
        with self.assertRaises(ValueError):
            validate_relative_posix_path("C:/windows/path.txt")

    def test_discover_manifests_in_multi_project_root(self) -> None:
        sync_root = self.base / "sync_repo"
        proj_a = self.base / "proj_a"
        proj_b = self.base / "proj_b"
        self._write(proj_a, "a.c", "a")
        self._write(proj_b, "b.c", "b")

        execute_pack(generate_pack_plan(proj_a, sync_root / "proj_a", ".bak", project="alpha"))
        execute_pack(generate_pack_plan(proj_b, sync_root / "nested" / "proj_b", ".txt", project="beta"))

        discovered = discover_manifests(sync_root)
        names = [m.project for _, m in discovered]
        self.assertEqual(names, ["alpha", "beta"])

        direct = discover_manifests(sync_root / "proj_a")
        self.assertEqual(len(direct), 1)
        self.assertEqual(direct[0][1].project, "alpha")

    def test_legacy_export_handles_directories_safely(self) -> None:
        (self.src / "sub").mkdir()
        self._write(self.src, "sub/file.c", "ok")

        plan = generate_export_plan(self.src, self.packed, ".bak", target_type="dir")
        execute_export(plan)
        self.assertTrue((self.packed / "sub.bak").is_dir())


if __name__ == "__main__":
    unittest.main()
