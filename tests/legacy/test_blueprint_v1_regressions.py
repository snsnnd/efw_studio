"""蓝图 v2 §1.1 已核实缺陷的 legacy 回归占位（M0）。

这些用例断言的是蓝图 v2 的期望行为，当前 `efw_studio/project.py` 实现必然失败，
所以统一标记 `expectedFailure`。M0 只固化缺陷，不修改 legacy 生成器；
对应实现切换后去掉装饰器，即可转为正向验收。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from efw_studio.fsutil import ServiceError
from efw_studio.service import dispatch, wait_for_index

BRANCH_SOURCE = """/* @efw.function type=processor.custom */
bool should_run(void) { return true; }
/* @efw.function type=actuator.custom */
void on_true(void) {}
/* @efw.function type=actuator.custom */
void on_false(void) {}
"""


class BlueprintV1RegressionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "demo"
        self.path = str(self.root)
        dispatch("project.create", {"path": self.path, "name": "blink_demo"})
        (self.root / "src" / "branch.c").write_text(BRANCH_SOURCE, encoding="utf-8", newline="\n")

    def tearDown(self):
        wait_for_index(self.path)
        self._tmp.cleanup()

    def _write_model(self, model: dict) -> None:
        opened = dispatch("project.open", {"path": self.path})
        dispatch("file.write", {
            "path": self.path,
            "name": "efw.json",
            "content": json.dumps(model),
            "rev": opened["revision"],
        })

    def _main_c(self) -> str:
        preview = dispatch("generate.preview", {"path": self.path})
        return next(item["content"] for item in preview["files"] if item["name"] == "generated/main.c")

    @unittest.expectedFailure
    def test_logic_if_with_period_ms_must_still_branch(self):
        """§1.1：task.tick 填了 period_ms 后，同一 logic.if 图变成两条分支都无条件调用。"""
        model = {
            "version": 1,
            "name": "blink_demo",
            "components": [
                {"id": "task1", "type": "task.tick", "props": {"period_ms": 10}},
                {"id": "condition1", "type": "processor.custom", "props": {"run_fn": "should_run"}},
                {"id": "if1", "type": "logic.if"},
                {"id": "true1", "type": "actuator.custom", "props": {"write_fn": "on_true"}},
                {"id": "false1", "type": "actuator.custom", "props": {"write_fn": "on_false"}},
            ],
            "links": [
                {"from": "task1.tick", "to": "condition1.run"},
                {"from": "condition1.done", "to": "if1.run"},
                {"from": "condition1.out", "to": "if1.condition"},
                {"from": "if1.true", "to": "true1.run"},
                {"from": "if1.false", "to": "false1.run"},
            ],
        }
        self.assertTrue(dispatch("project.analyze", {"path": self.path, "model": model})["ok"])
        self._write_model(model)
        main_c = self._main_c()
        self.assertIn("if (condition1_out)", main_c)

    @unittest.expectedFailure
    def test_preview_must_refuse_when_analysis_has_error(self):
        """§1.1：绑定了不存在的函数时 analyze 报 error，但 generate_preview 仍返回缺业务调用的产物。"""
        model = {
            "version": 1,
            "name": "blink_demo",
            "components": [
                {"id": "task1", "type": "task.tick", "props": {"period_ms": 10}},
                {"id": "act1", "type": "actuator.custom", "props": {"write_fn": "missing_fn"}},
            ],
            "links": [{"from": "task1.tick", "to": "act1.run"}],
        }
        info = dispatch("project.analyze", {"path": self.path, "model": model})
        self.assertFalse(info["ok"])
        self._write_model(model)
        with self.assertRaises(ServiceError):
            dispatch("generate.preview", {"path": self.path})

    @unittest.expectedFailure
    def test_link_array_order_must_not_change_generated_code(self):
        """§1 P3：打乱 links 数组顺序会改变生成结果，违反产物确定性。"""
        components = [
            {"id": "task1", "type": "task.tick", "props": {"period_ms": 10}},
            {"id": "act1", "type": "actuator.custom", "props": {"write_fn": "on_true"}},
            {"id": "act2", "type": "actuator.custom", "props": {"write_fn": "on_false"}},
        ]
        forward = {
            "version": 1,
            "name": "blink_demo",
            "components": components,
            "links": [
                {"from": "task1.tick", "to": "act1.run"},
                {"from": "task1.tick", "to": "act2.run"},
            ],
        }
        reordered = {**forward, "links": list(reversed(forward["links"]))}
        self.assertTrue(dispatch("project.analyze", {"path": self.path, "model": forward})["ok"])
        self._write_model(forward)
        first = self._main_c()
        self._write_model(reordered)
        second = self._main_c()
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
