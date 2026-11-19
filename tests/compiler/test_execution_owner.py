"""执行 owner 的静态边界：生成/示例路径不得重新引入手工 pump 或第二套状态机。"""
from __future__ import annotations

import unittest
from pathlib import Path

from efw_studio.project_session import load_snapshot
from efw_studio.compiler.pipeline import compile_project

REPO = Path(__file__).resolve().parents[2]


class ExecutionOwnerGuardTest(unittest.TestCase):
    def test_examples_do_not_use_manual_module_pump(self) -> None:
        forbidden = ("efw_component_tick", "efw_module_poll_all", "efw_module_poll(")
        offenders: list[str] = []
        for path in (REPO / "examples").rglob("*.c"):
            text = path.read_text(encoding="utf-8", errors="replace")
            if any(token in text for token in forbidden):
                offenders.append(path.relative_to(REPO).as_posix())
        self.assertEqual(offenders, [])

    def test_generated_artifacts_have_one_dispatcher(self) -> None:
        result = compile_project(load_snapshot(REPO / "schemas" / "fixtures" / "state_demo_project"))
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        content = {item.name: item.content for item in result.artifacts}
        app = content["generated/efw_app.c"]
        self.assertNotIn("efw_module_poll_all", app)
        self.assertNotIn("efw_component_tick", app)
        self.assertNotIn("efw_scheduler_tick", app)
        self.assertNotIn("efw_sm_", app)
        # 状态机 region 由生成器内联，不依赖库内 efw_sm_* 运行时。
        self.assertIn("efw_state_step_", app)


if __name__ == "__main__":
    unittest.main()
