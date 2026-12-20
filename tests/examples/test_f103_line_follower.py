"""F103 循线车示例：Studio 蓝图 → 检查 → 生成代码的完整闭环。"""
from __future__ import annotations

import unittest
from pathlib import Path

from efw_studio.compiler.pipeline import check_project, compile_project
from efw_studio.project_session import load_snapshot

REPO = Path(__file__).resolve().parents[2]
PROJECT = REPO / "examples" / "f103_line_follower" / "line_follower_f103"


class LineFollowerExampleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.snapshot = load_snapshot(PROJECT)

    def test_blueprint_checks_with_expected_plan(self) -> None:
        result = check_project(self.snapshot)
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        self.assertEqual(result.diagnostics, ())
        self.assertEqual(
            result.plan["task_order"],
            ["task/sensing/sense_tick", "task/control/control_tick"],
        )
        tasks = {task["id"]: task for task in result.plan["tasks"]}
        self.assertEqual(tasks["task/control/control_tick"]["config"]["period_ms"], 10)
        self.assertEqual(tasks["task/sensing/sense_tick"]["config"]["period_ms"], 10)
        self.assertEqual(
            [step["node_id"] for step in tasks["task/control/control_tick"]["steps"]],
            ["subscribe_line", "line_control", "motor"],
        )
        self.assertEqual(
            [step["node_id"] for step in tasks["task/sensing/sense_tick"]["steps"]],
            ["line_sensor", "publish_line"],
        )

        initialization = result.plan["initialization"]
        self.assertEqual(initialization["module_order"], ["sensing", "control"])
        sensing, control = initialization["modules"]
        self.assertEqual(sensing["module"], "sensing")
        self.assertEqual(sensing["binding_order"], ["line_sensor", "sense_init"])
        self.assertEqual(sensing["task_init"]["id"], "init/sensing/sense_boot")
        self.assertEqual(control["module"], "control")
        self.assertEqual(control["binding_order"], ["car_init", "line_control", "motor"])
        self.assertEqual(control["task_init"]["id"], "init/control/boot")
        self.assertEqual(
            result.plan["shutdown"],
            [
                "control/motor",
                "control/line_control",
                "control/car_init",
                "sensing/sense_init",
                "sensing/line_sensor",
            ],
        )

        channels = result.plan["channels"]
        self.assertEqual(len(channels), 1)
        self.assertEqual(channels[0]["name"], "line_state")
        self.assertEqual(channels[0]["payload_type"], "u8")
        self.assertEqual(channels[0]["publisher"], "sensing")
        self.assertEqual(channels[0]["subscribers"], ["control"])

    def test_cross_module_data_uses_topic(self) -> None:
        result = compile_project(self.snapshot)
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        content = {item.name: item.content for item in result.artifacts}
        app = content["generated/efw_app.c"]
        self.assertIn("efw_topic_line_topic", app)
        self.assertIn("efw_mailbox_publish_owned", app)
        self.assertIn("efw_mailbox_read_new_owned", app)
        self.assertIn("uint8_t value = LineSensor_EfwUpdate();", app)
        self.assertIn("LineControl_EfwUpdate(in_mask);", app)
        self.assertLess(
            app.index("static efw_status_t efw_task_sensing_sense_tick"),
            app.index("static efw_status_t efw_task_control_control_tick"),
        )
        self.assertNotIn("CarContext", app)

    def test_generated_calls_are_wired(self) -> None:
        result = compile_project(self.snapshot)
        self.assertTrue(result.ok, msg="\n".join(item.message for item in result.diagnostics))
        content = {item.name: item.content for item in result.artifacts}
        app = content["generated/efw_app.c"]
        self.assertIn("extern uint8_t LineSensor_EfwUpdate(void);", app)
        self.assertIn("extern void LineControl_EfwUpdate(uint8_t);", app)
        self.assertIn("extern void Motor_EfwApply(void);", app)
        self.assertIn("extern void MotorControl_EfwInit(void);", app)
        self.assertIn("extern void MotorControl_EfwStop(void);", app)
        self.assertIn("extern void LineSensor_EfwInit(void);", app)
        self.assertIn("static efw_status_t efw_init_sensing_sense_boot(void *ctx)", app)
        self.assertIn("static efw_status_t efw_init_control_boot(void *ctx)", app)
        self.assertIn("efw_init_sensing_sense_boot(NULL);", app)
        self.assertIn("efw_init_control_boot(NULL);", app)
        self.assertIn('"task/control/control_tick"', app)
        self.assertIn('"task/sensing/sense_tick"', app)
        self.assertIn("LineSensor_EfwUpdate();", app)
        self.assertIn("LineControl_EfwUpdate(in_mask);", app)
        self.assertIn("Motor_EfwApply();", app)
        self.assertIn("MotorControl_EfwStop();", app)
        self.assertNotIn("efw_pid_run", app)
        self.assertNotIn("efw_moving_avg_run", app)

    def test_keil_project_and_cube_files_exist(self) -> None:
        self.assertTrue((PROJECT / "line_follower_f103.ioc").is_file())
        self.assertTrue((PROJECT / "MDK-ARM" / "line_follower_f103.uvprojx").is_file())
        self.assertTrue((PROJECT / "MDK-ARM" / "startup_stm32f103xb.s").is_file())
        self.assertTrue((PROJECT / "Core" / "Src" / "sensing" / "line_sensor.c").is_file())
        self.assertTrue((PROJECT / "Core" / "Src" / "sensing" / "sensing_context.c").is_file())
        self.assertTrue((PROJECT / "Core" / "Src" / "control" / "line_control.c").is_file())
        self.assertTrue((PROJECT / "Core" / "Src" / "control" / "control_context.c").is_file())
        self.assertTrue((PROJECT / "Core" / "Src" / "control" / "motor_control.c").is_file())
        self.assertTrue((PROJECT / ".efw" / "components" / "car.line_sensor.json").is_file())
        self.assertTrue((PROJECT / ".efw" / "components" / "car.line_control.json").is_file())


if __name__ == "__main__":
    unittest.main()
