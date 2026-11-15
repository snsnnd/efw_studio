"""黄金样例 line_car 的端到端流程。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from efw_studio.studio import cli

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "examples" / "line_car"


class LineCarEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self._cwd = os.getcwd()
        self._tmp = tempfile.TemporaryDirectory(dir=REPO)
        self.root = Path(self._tmp.name) / "line_car"
        shutil.copytree(EXAMPLE, self.root)
        shutil.rmtree(self.root / "generated", ignore_errors=True)
        os.chdir(self.root)

    def tearDown(self) -> None:
        os.chdir(self._cwd)
        self._tmp.cleanup()

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_full_pipeline(self) -> None:
        code, _, _ = self.run_cli("check")
        self.assertEqual(code, 0, "黄金样例自身应通过校验")

        code, out, _ = self.run_cli("gen")
        self.assertEqual(code, 0)
        self.assertIn("已生成", out)
        self.assertTrue((self.root / "generated" / "efw_generated.c").is_file())
        self.assertTrue((self.root / "generated" / "CMakeLists.txt").is_file())

        code, out, _ = self.run_cli("gen", "--check")
        self.assertEqual(code, 0, out)

        entry = self.root / "generated" / "efw_app_entry.c"
        text = entry.read_text(encoding="utf-8").replace(
            "    /* USER CODE END EFW_LOOP */",
            "    /* 用户控制循环：保持不动 */\n    /* USER CODE END EFW_LOOP */",
        )
        entry.write_text(text, encoding="utf-8", newline="\n")
        self.assertEqual(self.run_cli("gen")[0], 0)
        self.assertIn("用户控制循环", entry.read_text(encoding="utf-8"))
        self.assertEqual(self.run_cli("gen", "--check")[0], 0)

        self.assertEqual(self.run_cli("add", "--type", "hal.gpio", "--id", "gpio1")[0], 0)
        self.assertEqual(self.run_cli(
            "bind", "--id", "motor1", "--extra", "hal:gpio1"
        )[0], 0)
        motor = next(item for item in json.loads(
            (self.root / "efw.project.json").read_text(encoding="utf-8")
        )["components"] if item["id"] == "motor1")
        self.assertEqual(motor["io"], {"main": "hal:pwm1", "extra": ["hal:gpio1"]})

        self.assertEqual(self.run_cli("gen")[0], 0)
        self.assertEqual(self.run_cli("check")[0], 0)
        self.assertEqual(self.run_cli("gen", "--check")[0], 0)

        code, out, _ = self.run_cli("ls", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["data"]["components"]), 7)

        code, out, err = self.run_cli("build")
        self.assertIn(code, (0, 3), out + err)
        if code == 3:
            self.assertIn("TOOLING", out + err)

    def test_edit_flow(self) -> None:
        code, out, _ = self.run_cli("add", "--type", "sensor.ultrasonic", "--id", "us1")
        self.assertEqual(code, 0)
        self.assertIn("efw bind", out)
        code, _, _ = self.run_cli("bind", "--id", "us1", "--main", "hal:adc1")
        self.assertEqual(code, 0)
        self.assertEqual(self.run_cli("gen")[0], 0)
        self.assertEqual(self.run_cli("check")[0], 0)
        code, out, _ = self.run_cli("bind", "--id", "us1", "--extra", "hal:gpio1")
        self.assertEqual(code, 1)
        self.assertIn("UNKNOWN_IO", out)


if __name__ == "__main__":
    unittest.main()
