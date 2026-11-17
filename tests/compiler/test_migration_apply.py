"""迁移 apply：备份、原子提交、幂等、回滚与真实样本副本验收。"""
from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from efw_studio.cli import load_snapshot, main
from efw_studio.compiler.pipeline import check_project, compile_project
from efw_studio.migration import apply as apply_module
from efw_studio.migration.apply import apply_migration
from efw_studio.migration.dryrun import MODEL_FILE, plan_migration
from efw_studio.source.toolchain import detect_toolchain
from tests.compiler.test_migration import (
    CLEAN_SOURCE,
    clean_model,
    write_model,
    write_source,
)

REPO = Path(__file__).resolve().parents[2]
TOOL = detect_toolchain()


class MigrationApplyTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="efw_apply_", ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        write_model(self.root, clean_model())
        write_source(self.root, "src/m/code.c", CLEAN_SOURCE)

    def token(self) -> str:
        return plan_migration(self.root).token

    def test_apply_commits_model_and_backs_up(self) -> None:
        before = (self.root / MODEL_FILE).read_bytes()
        result = apply_migration(self.root, token=self.token(), operation_id="op-1")
        self.assertEqual(result.status, "applied", msg=[item.message for item in result.diagnostics])
        self.assertEqual(result.exit_code, 0)
        self.assertTrue(result.check_ok)
        self.assertEqual([item["path"] for item in result.files], ["efw.json", "layout.json"])
        self.assertEqual(json.loads((self.root / MODEL_FILE).read_text(encoding="utf-8"))["version"], 2)
        self.assertTrue((self.root / "layout.json").exists())
        backup = self.root / result.backup
        self.assertEqual((backup / "files" / MODEL_FILE).read_bytes(), before)
        self.assertTrue((self.root / ".efw" / "migrations" / "op-1.json").exists())

    def test_repeat_with_same_operation_is_idempotent(self) -> None:
        token = self.token()
        first = apply_migration(self.root, token=token, operation_id="op-1")
        model_after = (self.root / MODEL_FILE).read_bytes()
        backups = list((self.root / ".efw" / "backups").iterdir())
        second = apply_migration(self.root, token=token, operation_id="op-1")
        self.assertEqual(second.status, "already-applied")
        self.assertEqual(second.exit_code, 0)
        self.assertEqual((self.root / MODEL_FILE).read_bytes(), model_after)
        self.assertEqual(list((self.root / ".efw" / "backups").iterdir()), backups)
        self.assertEqual(first.backup, second.backup)

    def test_new_operation_on_v2_is_noop(self) -> None:
        token = self.token()
        apply_migration(self.root, token=token, operation_id="op-1")
        result = apply_migration(self.root, token=token, operation_id="op-2")
        self.assertEqual(result.status, "noop")
        self.assertEqual(result.exit_code, 0)

    def test_blockers_never_write(self) -> None:
        model = clean_model()
        model["components"][2]["props"]["read_fn"] = ""
        write_model(self.root, model)
        before = (self.root / MODEL_FILE).read_bytes()
        result = apply_migration(self.root, token=self.token(), operation_id="op-1")
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual((self.root / MODEL_FILE).read_bytes(), before)
        self.assertFalse((self.root / ".efw" / "backups").exists())

    def test_token_mismatch_never_writes(self) -> None:
        before = (self.root / MODEL_FILE).read_bytes()
        result = apply_migration(self.root, token="0" * 64, operation_id="op-1")
        self.assertEqual(result.status, "invalid")
        self.assertEqual({item.reason for item in result.diagnostics}, {"token-mismatch"})
        self.assertEqual(result.exit_code, 2)
        self.assertEqual((self.root / MODEL_FILE).read_bytes(), before)

    def test_operation_conflict_never_writes(self) -> None:
        token = self.token()
        apply_migration(self.root, token=token, operation_id="op-1")
        result = apply_migration(self.root, token="0" * 64, operation_id="op-1")
        self.assertEqual(result.status, "invalid")
        self.assertEqual({item.reason for item in result.diagnostics}, {"operation-id-conflict"})

    def test_existing_lock_blocks_apply(self) -> None:
        lock = self.root / ".efw" / "migrate.lock"
        lock.parent.mkdir(parents=True)
        lock.write_text("busy", encoding="utf-8")
        before = (self.root / MODEL_FILE).read_bytes()
        result = apply_migration(self.root, token=self.token(), operation_id="op-1")
        self.assertEqual(result.status, "invalid")
        self.assertEqual({item.reason for item in result.diagnostics}, {"migration-busy"})
        self.assertEqual((self.root / MODEL_FILE).read_bytes(), before)

    def test_backup_conflict_never_writes(self) -> None:
        before = (self.root / MODEL_FILE).read_bytes()
        digest = apply_module._original_digest(before, None)
        backup = self.root / ".efw" / "backups" / digest
        backup.mkdir(parents=True)
        (backup / "manifest.json").write_text('{"version": 1, "files": []}', encoding="utf-8")
        result = apply_migration(self.root, token=self.token(), operation_id="op-1")
        self.assertEqual(result.status, "invalid")
        self.assertEqual({item.reason for item in result.diagnostics}, {"backup-conflict"})
        self.assertEqual((self.root / MODEL_FILE).read_bytes(), before)

    def test_post_check_failure_rolls_back(self) -> None:
        before = (self.root / MODEL_FILE).read_bytes()

        class Failed:
            ok = False
            diagnostics = ()

        with mock.patch.object(apply_module, "_post_check", return_value=Failed()):
            result = apply_migration(self.root, token=self.token(), operation_id="op-1")
        self.assertEqual(result.status, "blocked")
        self.assertEqual({item.reason for item in result.diagnostics}, {"post-check-failed"})
        self.assertEqual((self.root / MODEL_FILE).read_bytes(), before)
        self.assertFalse((self.root / "layout.json").exists())
        self.assertFalse((self.root / ".efw" / "migrations" / "op-1.json").exists())
        self.assertFalse((self.root / ".efw" / "migrate.lock").exists())
        self.assertTrue((self.root / ".efw" / "backups").is_dir())

    def test_write_failure_rolls_back(self) -> None:
        before = (self.root / MODEL_FILE).read_bytes()
        real = apply_module.atomic_write
        calls = {"count": 0}

        def flaky(path, content):
            calls["count"] += 1
            if calls["count"] == 3:
                raise OSError("disk full")
            real(path, content)

        with mock.patch.object(apply_module, "atomic_write", side_effect=flaky):
            result = apply_migration(self.root, token=self.token(), operation_id="op-1")
        self.assertEqual(result.status, "invalid")
        self.assertEqual({item.reason for item in result.diagnostics}, {"apply-io-error"})
        self.assertEqual((self.root / MODEL_FILE).read_bytes(), before)
        self.assertFalse((self.root / "layout.json").exists())
        self.assertFalse((self.root / ".efw" / "migrations" / "op-1.json").exists())

    def test_invalid_operation_id_never_writes(self) -> None:
        before = (self.root / MODEL_FILE).read_bytes()
        result = apply_migration(self.root, token=self.token(), operation_id="../escape")
        self.assertEqual(result.status, "invalid")
        self.assertEqual({item.reason for item in result.diagnostics}, {"operation-id-invalid"})
        self.assertEqual(result.exit_code, 2)
        self.assertEqual((self.root / MODEL_FILE).read_bytes(), before)

    def test_restore_failure_reports_and_releases_lock(self) -> None:
        class Failed:
            ok = False
            diagnostics = ()

        with mock.patch.object(apply_module, "_post_check", return_value=Failed()), mock.patch.object(
            apply_module, "_restore", side_effect=OSError("read-only")
        ):
            result = apply_migration(self.root, token=self.token(), operation_id="op-1")
        self.assertEqual(result.status, "blocked")
        reasons = {item.reason for item in result.diagnostics}
        self.assertIn("post-check-failed", reasons)
        self.assertIn("restore-failed", reasons)
        self.assertFalse((self.root / ".efw" / "migrate.lock").exists())

    def test_tampered_backup_is_rejected(self) -> None:
        before = (self.root / MODEL_FILE).read_bytes()
        digest = apply_module._original_digest(before, None)
        backup = apply_module._create_backup(self.root, digest, before, None)
        (backup / "files" / MODEL_FILE).write_bytes(b"tampered")
        result = apply_migration(self.root, token=self.token(), operation_id="op-1")
        self.assertEqual(result.status, "invalid")
        self.assertEqual({item.reason for item in result.diagnostics}, {"backup-conflict"})
        self.assertEqual((self.root / MODEL_FILE).read_bytes(), before)
        self.assertFalse((self.root / ".efw" / "migrate.lock").exists())

    def guarded_source(self) -> str:
        return (
            "#ifdef EFW_ALT\n"
            "float read_value(void);\n"
            "void write_value(float value);\n"
            "float read_value(void) { return 1.0f; }\n"
            "void write_value(float value) { (void)value; }\n"
            "#endif\n"
        )

    def test_post_check_keeps_cli_defines(self) -> None:
        write_source(self.root, "src/m/code.c", self.guarded_source())
        defines = (("EFW_ALT", "1"),)
        report = plan_migration(self.root, defines=defines)
        self.assertTrue(report.ready, msg="\n".join(item.message for item in report.diagnostics))
        applied = apply_migration(
            self.root,
            token=report.token,
            operation_id="op-1",
            defines=defines,
        )
        self.assertEqual(applied.status, "applied", msg=[item.message for item in applied.diagnostics])

    def test_v1_build_context_is_preserved(self) -> None:
        write_source(self.root, "src/m/code.c", self.guarded_source())
        model = clean_model()
        model["build"] = {"defines": {"EFW_ALT": "1"}}
        write_model(self.root, model)
        report = plan_migration(self.root)
        self.assertTrue(report.ready, msg="\n".join(item.message for item in report.diagnostics))
        self.assertEqual(
            report.candidate["build"],
            {
                "backend": "host_cmake",
                "compiler_id": "gcc",
                "configuration": "Debug",
                "defines": {"EFW_ALT": "1"},
            },
        )
        applied = apply_migration(self.root, token=report.token, operation_id="op-1")
        self.assertEqual(applied.status, "applied", msg=[item.message for item in applied.diagnostics])

    def test_cli_apply_and_required_flags(self) -> None:
        token = self.token()
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = main(
                [
                    "migrate",
                    str(self.root),
                    "--apply",
                    "--token",
                    token,
                    "--operation-id",
                    "cli-1",
                    "--json",
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["status"], "applied")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            missing = main(["migrate", str(self.root), "--apply", "--json"])
        self.assertEqual(missing, 2)


@unittest.skipUnless(TOOL is not None, "没有可用的 C 工具链（EFW_CC/arm-none-eabi-gcc/gcc）")
class RealSampleApplyTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="efw_apply_sample_", ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)

    def copy_sample(self, name: str) -> Path:
        source = REPO / "examples" / name
        target = Path(self._tmp.name) / name.replace("/", "_")
        shutil.copytree(
            source,
            target,
            ignore=shutil.ignore_patterns(".efw", "build", "generated", "Objects", "Listings"),
        )
        return target

    def test_component_binding_demo_copy(self) -> None:
        root = self.copy_sample("component_binding_demo")
        context = {"c_type": "SensorContext", "header": "src/components.h"}
        report = plan_migration(root, context=context)
        self.assertTrue(report.ready, msg="\n".join(item.message for item in report.diagnostics))
        self.assertTrue(report.check_ok)
        applied = apply_migration(root, token=report.token, operation_id="sample-component", context=context)
        self.assertEqual(applied.status, "applied", msg=[item.message for item in applied.diagnostics])
        snapshot = load_snapshot(root)
        self.assertTrue(check_project(snapshot).ok)
        compiled = compile_project(snapshot)
        self.assertTrue(compiled.ok, msg="\n".join(item.message for item in compiled.diagnostics))
        app = {item.name: item.content for item in compiled.artifacts}["generated/efw_app.c"]
        self.assertIn("static SensorContext efw_context_sensor1 = { .scale = 1.0f };", app)
        self.assertIn("read_temperature(&efw_context_sensor1)", app)

    def test_blink_demo_copy(self) -> None:
        root = self.copy_sample("blink_demo")
        report = plan_migration(root)
        self.assertTrue(report.ready, msg="\n".join(item.message for item in report.diagnostics))
        applied = apply_migration(root, token=report.token, operation_id="sample-blink")
        self.assertEqual(applied.status, "applied", msg=[item.message for item in applied.diagnostics])
        self.assertTrue(check_project(load_snapshot(root)).ok)

    def test_zhixianxunji_copy(self) -> None:
        # 保持与原工程相同的目录深度，使 Keil 的 ../../../../efw/include 生效。
        target = Path(self._tmp.name) / "examples" / "zhixianxunji" / "mishiduobao_f103"
        shutil.copytree(
            REPO / "examples" / "zhixianxunji" / "mishiduobao_f103",
            target,
            ignore=shutil.ignore_patterns(".efw", "build", "generated", "Objects", "Listings"),
        )
        shutil.copytree(REPO / "efw" / "include", Path(self._tmp.name) / "efw" / "include")
        root = target
        context = {
            "c_type": "RobotContext",
            "header": "Core/Inc/robot_context.h",
            "accessor": "RobotContext_Global",
        }
        report = plan_migration(root, context=context)
        self.assertTrue(report.ready, msg="\n".join(item.message for item in report.diagnostics))
        self.assertTrue(report.check_ok)
        applied = apply_migration(root, token=report.token, operation_id="sample-tracker", context=context)
        self.assertEqual(applied.status, "applied", msg=[item.message for item in applied.diagnostics])
        self.assertTrue(check_project(load_snapshot(root)).ok)
