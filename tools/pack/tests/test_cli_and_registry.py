"""Integration tests for registry, pack.toml config, and CLI workflows."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from typer.testing import CliRunner

from renamer.cli import app
from renamer.config import load_pack_config
from renamer.registry import ProjectRecord, ProjectRegistry


class TestRegistryConfigAndCLI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.registry_file = self.base / "registry" / "projects.json"
        self._prev_env = os.environ.get("RENAMER_REGISTRY")
        os.environ["RENAMER_REGISTRY"] = str(self.registry_file)
        self.runner = CliRunner()

    def tearDown(self) -> None:
        if self._prev_env is None:
            os.environ.pop("RENAMER_REGISTRY", None)
        else:
            os.environ["RENAMER_REGISTRY"] = self._prev_env
        self._tmp.cleanup()

    def _write(self, root: Path, rel: str, text: str) -> Path:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        return target

    def test_registry_crud_and_prune(self) -> None:
        reg = ProjectRegistry(self.registry_file)
        existing_out = self.base / "out_ok"
        existing_out.mkdir()

        reg.record_project(
            ProjectRecord(
                name="proj_ok",
                source_dir=str(self.base / "src_ok"),
                output_dir=str(existing_out),
                suffix=".bak",
                file_count=3,
                updated_at="2026-12-27T10:00:00+00:00",
                manifest_path=str(existing_out / ".pack-manifest.json"),
            )
        )
        reg.record_project(
            ProjectRecord(
                name="proj_missing",
                source_dir=str(self.base / "src_gone"),
                output_dir=str(self.base / "does_not_exist"),
                suffix=".txt",
                file_count=1,
                updated_at="2026-12-27T09:00:00+00:00",
                manifest_path="",
            )
        )

        self.assertIsNotNone(reg.get_project("PROJ_OK"))
        self.assertEqual([r.name for r in reg.list_projects()], ["proj_ok", "proj_missing"])

        pruned = reg.prune_missing()
        self.assertEqual(pruned, ["proj_missing"])
        self.assertEqual([r.name for r in reg.list_projects()], ["proj_ok"])
        self.assertTrue(reg.remove_project("proj_ok"))
        self.assertEqual(reg.list_projects(), [])

    def test_pack_config_loading(self) -> None:
        cfg_file = self._write(
            self.base,
            "proj/pack.toml",
            '[pack]\nproject = "fw"\noutput = "../sync"\ninto_subdir = true\n'
            'suffix = ".dat"\nsync = true\ninclude = ["*.c", "*.h"]\n',
        )
        cfg = load_pack_config(cfg_file)
        self.assertEqual(cfg.project, "fw")
        self.assertEqual(cfg.suffix, ".dat")
        self.assertTrue(cfg.into_subdir)
        self.assertTrue(cfg.sync)
        self.assertEqual(cfg.include, ["*.c", "*.h"])

    def test_cli_pack_records_project_and_repacks_by_name(self) -> None:
        proj = self.base / "can_tool"
        sync_repo = self.base / "sync_repo"
        self._write(proj, "src/main.c", "int main(void){return 0;}\n")

        res = self.runner.invoke(
            app,
            [
                "pack",
                str(proj),
                "-o",
                str(sync_repo),
                "--into-subdir",
                "-s",
                ".bak",
                "--sync",
                "-y",
            ],
        )
        self.assertEqual(res.exit_code, 0, msg=res.output)
        self.assertTrue((sync_repo / "can_tool" / "src" / "main.c.bak").is_file())

        # Verify project was recorded in local registry
        reg = ProjectRegistry(self.registry_file)
        rec = reg.get_project("can_tool")
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec.file_count, 1)

        # Add a second file and re-pack purely by project name!
        self._write(proj, "inc/can.h", "#pragma once\n")
        res2 = self.runner.invoke(app, ["pack", "-p", "can_tool", "-y"])
        self.assertEqual(res2.exit_code, 0, msg=res2.output)
        self.assertTrue((sync_repo / "can_tool" / "inc" / "can.h.bak").is_file())

        # `projects` command shows recorded project
        res_list = self.runner.invoke(app, ["projects"])
        self.assertEqual(res_list.exit_code, 0, msg=res_list.output)
        self.assertIn("can_tool", res_list.output)

    def test_cli_unpack_selects_project_from_registry_and_multi_project_repo(self) -> None:
        proj_a = self.base / "alpha_src"
        proj_b = self.base / "beta_src"
        sync_repo = self.base / "sync_repo"

        self._write(proj_a, "alpha.c", "alpha code\n")
        self._write(proj_b, "beta.c", "beta code\n")

        r1 = self.runner.invoke(
            app,
            ["pack", str(proj_a), "-p", "alpha", "-o", str(sync_repo), "--into-subdir", "-s", ".bak", "-y"],
        )
        r2 = self.runner.invoke(
            app,
            ["pack", str(proj_b), "-p", "beta", "-o", str(sync_repo), "--into-subdir", "-s", ".bak", "-y"],
        )
        self.assertEqual(r1.exit_code, 0, msg=r1.output)
        self.assertEqual(r2.exit_code, 0, msg=r2.output)

        # 1) Select by project name from local registry (without passing packed path)
        out_reg = self.base / "restored_from_registry"
        r_unp1 = self.runner.invoke(app, ["unpack", "-p", "alpha", "-o", str(out_reg), "-y"])
        self.assertEqual(r_unp1.exit_code, 0, msg=r_unp1.output)
        self.assertEqual((out_reg / "alpha.c").read_text(encoding="utf-8"), "alpha code\n")

        # 2) Interactive selection from multi-project cloned directory (pick #2 -> beta)
        out_pick = self.base / "restored_beta"
        r_unp2 = self.runner.invoke(
            app,
            ["unpack", str(sync_repo), "-o", str(out_pick), "-y"],
            input="2\n",
        )
        self.assertEqual(r_unp2.exit_code, 0, msg=r_unp2.output)
        self.assertEqual((out_pick / "beta.c").read_text(encoding="utf-8"), "beta code\n")

        # 3) Unpack all projects from shared repo
        out_all = self.base / "restored_all"
        r_unp_all = self.runner.invoke(
            app,
            ["unpack", str(sync_repo), "--all", "-o", str(out_all), "-y"],
        )
        self.assertEqual(r_unp_all.exit_code, 0, msg=r_unp_all.output)
        self.assertTrue((out_all / "alpha" / "alpha.c").is_file())
        self.assertTrue((out_all / "beta" / "beta.c").is_file())

        # 4) Verify packed and unpacked modes via CLI
        r_v1 = self.runner.invoke(app, ["verify", str(sync_repo), "-p", "alpha"])
        self.assertEqual(r_v1.exit_code, 0, msg=r_v1.output)

        r_v2 = self.runner.invoke(
            app,
            [
                "verify",
                str(out_reg),
                "--mode",
                "unpacked",
                "--manifest-dir",
                str(sync_repo / "alpha"),
            ],
        )
        self.assertEqual(r_v2.exit_code, 0, msg=r_v2.output)

        # Corrupt unpacked file -> verify returns exit code 1
        (out_reg / "alpha.c").write_text("modified\n", encoding="utf-8")
        r_v3 = self.runner.invoke(
            app,
            [
                "verify",
                str(out_reg),
                "--mode",
                "unpacked",
                "--manifest-dir",
                str(sync_repo / "alpha"),
            ],
        )
        self.assertEqual(r_v3.exit_code, 1, msg=r_v3.output)

    def test_cli_legacy_run_alias(self) -> None:
        proj = self.base / "legacy_proj"
        out = self.base / "legacy_out"
        self._write(proj, "a.txt", "hello")
        res = self.runner.invoke(
            app, ["run", str(proj), "-o", str(out), "-s", ".bak", "-y"]
        )
        self.assertEqual(res.exit_code, 0, msg=res.output)
        self.assertTrue((out / "a.txt.bak").is_file())

    def test_cli_pack_auto_loads_pack_toml_and_interactive_registry_unpack(self) -> None:
        proj1 = self.base / "fw_one"
        proj2 = self.base / "fw_two"
        self._write(proj1, "main.c", "int one = 1;\n")
        self._write(proj1, "pack.toml", '[pack]\nproject = "fw_one"\noutput = "../sync"\ninto_subdir = true\nsuffix = ".txt"\n')
        self._write(proj2, "main.c", "int two = 2;\n")

        r1 = self.runner.invoke(app, ["pack", str(proj1), "-y"])
        self.assertEqual(r1.exit_code, 0, msg=r1.output)
        self.assertTrue((self.base / "sync" / "fw_one" / "main.c.txt").is_file())

        r2 = self.runner.invoke(
            app,
            ["pack", str(proj2), "-o", str(self.base / "sync"), "--into-subdir", "-s", ".bak", "-y"],
        )
        self.assertEqual(r2.exit_code, 0, msg=r2.output)

        # Interactive unpack from local registry selecting by project name
        restored = self.base / "fw_one_restored"
        r3 = self.runner.invoke(
            app,
            ["unpack", "-o", str(restored), "-y"],
            input="fw_one\n",
        )
        self.assertEqual(r3.exit_code, 0, msg=r3.output)
        self.assertEqual(
            (restored / "main.c").read_text(encoding="utf-8"),
            "int one = 1;\n",
        )


if __name__ == "__main__":
    unittest.main()
