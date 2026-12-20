"""CLI 行为（M2 只读预览）：check/generate 的退出码与输出，不写工程目录。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PROJECT = REPO / "schemas" / "fixtures" / "sensor_demo_project"
ALGORITHM_PROJECT = REPO / "schemas" / "fixtures" / "algorithm_demo_project"


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    return subprocess.run(
        [sys.executable, "-m", "efw_studio.cli", *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


class CliTest(unittest.TestCase):
    def test_check_reports_fingerprint(self) -> None:
        result = run_cli("check", str(PROJECT))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertTrue(result.stdout.startswith("OK input_fingerprint="), msg=result.stdout)

    def test_check_json_lists_task_order(self) -> None:
        result = run_cli("check", str(PROJECT), "--json")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["task_order"], ["task/sensing/sample_tick"])
        self.assertEqual(payload["diagnostics"], [])

    def test_generate_reports_eight_artifacts(self) -> None:
        result = run_cli("generate", str(PROJECT))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        lines = result.stdout.strip().splitlines()
        self.assertEqual(lines[0], "OK artifacts=8")
        self.assertEqual(len(lines[1:]), 8)
        self.assertFalse((PROJECT / "generated").exists(), "M2 预览不得写盘")

    def test_algorithm_project_uses_the_same_pipeline(self) -> None:
        checked = run_cli("check", str(ALGORITHM_PROJECT), "--json")
        self.assertEqual(checked.returncode, 0, msg=checked.stderr)
        payload = json.loads(checked.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["task_order"], ["task/control/control_tick"])

        generated = run_cli("generate", str(ALGORITHM_PROJECT))
        self.assertEqual(generated.returncode, 0, msg=generated.stderr)
        self.assertEqual(generated.stdout.strip().splitlines()[0], "OK artifacts=8")
        self.assertFalse((ALGORITHM_PROJECT / "generated").exists(), "CLI 预览不得写盘")

    def test_generate_commit_writes_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "commit_demo"
            initialized = run_cli("init", str(project))
            self.assertEqual(initialized.returncode, 0, msg=initialized.stderr)
            committed = run_cli("generate", str(project), "--commit", "--operation-id", "cli-test-1", "--json")
            self.assertEqual(committed.returncode, 0, msg=committed.stderr)
            payload = json.loads(committed.stdout)
            self.assertTrue(payload["ok"])
            self.assertTrue((project / "efw.lock").is_file())
            self.assertTrue((project / "generated" / "CMakeLists.txt").is_file())

    def test_doctor_reports_initialized_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "doctor_demo"
            self.assertEqual(run_cli("init", str(project)).returncode, 0)
            self.assertEqual(run_cli("generate", str(project), "--commit", "--operation-id", "doctor-1").returncode, 0)
            result = run_cli("doctor", str(project), "--json")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertTrue(json.loads(result.stdout)["ok"])

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "broken"
            project.mkdir()
            model = json.loads((PROJECT / "efw.json").read_text(encoding="utf-8"))
            model["tick_ms"] = 0
            (project / "efw.json").write_text(json.dumps(model), encoding="utf-8")
            result = run_cli("check", str(project))
        self.assertEqual(result.returncode, 1)
        self.assertIn("EFW0101", result.stderr)

    def test_missing_project_exits_two(self) -> None:
        result = run_cli("check", str(REPO / "schemas" / "fixtures" / "missing_project"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("无法读取工程", result.stderr)


if __name__ == "__main__":
    unittest.main()
