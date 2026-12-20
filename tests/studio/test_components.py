"""工程组件：.efw/components 合并、保存、删除与限制。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from efw_studio.compiler.api import ProjectSnapshot, SourceFile
from efw_studio.compiler.canonical import sha256_hex
from efw_studio.compiler.pipeline import check_project, compile_project
from efw_studio.compiler.registry import load_registry
from efw_studio.fsutil import ServiceError
from efw_studio.project_session import source_paths
from efw_studio.source.snapshot import FunctionFact, build_index
from efw_studio.studio import components

REPO = Path(__file__).resolve().parents[2]

MODEL = {
    "version": 2,
    "name": "component_demo",
    "tick_ms": 1,
    "platform": {"kind": "host", "profile": "host_default"},
    "components": [],
    "links": [],
}


def adapter(identifier: str = "project.motor") -> dict:
    return {
        "version": 1,
        "id": identifier,
        "role": "adapter",
        "label": "工程电机",
        "category": "输出设备",
        "description": "工程自定义电机适配器。",
        "inputs": [
            {"name": "run", "channel": "event", "value_type": "void", "label": "执行", "description": "执行一次。"},
            {"name": "target", "channel": "data", "value_type": "f32", "label": "目标速度", "required": False, "description": "0 停止。"},
        ],
        "outputs": [
            {"name": "done", "channel": "event", "value_type": "void", "label": "完成", "description": "完成后发出。"},
        ],
        "props": [
            {"name": "scale", "kind": "number", "label": "缩放", "default": 1.0, "min": 0, "max": 10, "step": 0.1, "unit": "x", "hint": "速度缩放"},
        ],
        "port_policy": "fixed",
        "binding_contract": {
            "run_required": True,
            "init_optional": True,
            "stop_optional": True,
            "context_allowed": True,
            "run_returns": ["void", "status"],
            "max_params": 16,
        },
    }


def sensor_adapter() -> dict:
    return {
        "version": 1,
        "id": "project.sensor",
        "role": "adapter",
        "label": "工程传感器",
        "category": "输入设备",
        "inputs": [
            {"name": "run", "channel": "event", "value_type": "void"},
        ],
        "outputs": [
            {"name": "done", "channel": "event", "value_type": "void"},
            {"name": "value", "channel": "data", "value_type": "f32"},
        ],
        "props": [],
        "port_policy": "fixed",
        "binding_contract": {
            "run_required": True,
            "init_optional": True,
            "stop_optional": True,
            "context_allowed": False,
            "run_returns": ["void", "value", "status"],
            "max_params": 16,
        },
    }


def preset(identifier: str = "project.motor_fast", extends: str = "project.motor") -> dict:
    return {
        "version": 1,
        "id": identifier,
        "role": "preset",
        "label": "快速电机",
        "category": "输出设备",
        "description": "继承工程电机的预设。",
        "extends": extends,
        "inputs": [],
        "outputs": [],
        "props": [],
        "port_policy": "fixed",
    }


class ProjectComponentsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="efw_components_")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "efw.json").write_text(json.dumps(MODEL, indent=2), encoding="utf-8")

    def test_save_lists_editable_project_component(self) -> None:
        result = components.save(str(self.root), adapter())
        self.assertTrue(result["saved"])
        entry = next(item for item in result["components"] if item["id"] == "project.motor")
        self.assertFalse(entry["builtin"])
        self.assertEqual(entry["role"], "adapter")
        self.assertEqual(entry["inputs"][1]["name"], "target")
        self.assertEqual(entry["props"][0]["step"], 0.1)
        self.assertTrue((self.root / ".efw" / "components" / "project.motor.json").is_file())
        registry, diagnostics = load_registry(project_root=self.root)
        self.assertEqual(diagnostics, ())
        self.assertIsNotNone(registry.get("project.motor"))

    def test_save_preset_inherits_project_adapter(self) -> None:
        components.save(str(self.root), adapter())
        result = components.save(str(self.root), preset())
        self.assertTrue(result["saved"])
        entry = next(item for item in result["components"] if item["id"] == "project.motor_fast")
        self.assertEqual(entry["role"], "preset")
        self.assertEqual(entry["extends"], "project.motor")
        self.assertEqual([port["name"] for port in entry["inputs"]], ["run", "target"])
        self.assertEqual([port["name"] for port in entry["outputs"]], ["done"])

    def test_component_revision_conflict_does_not_overwrite(self) -> None:
        first = components.save(str(self.root), adapter("project.revision"))
        entry = next(item for item in first["components"] if item["id"] == "project.revision")
        stale = entry["revision"]
        current = components.save(str(self.root), {**adapter("project.revision"), "label": "新版本"}, stale)
        self.assertNotEqual(current["components"], [])
        with self.assertRaises(ServiceError) as raised:
            components.save(str(self.root), {**adapter("project.revision"), "label": "过期版本"}, stale)
        self.assertEqual(raised.exception.code, "CONFLICT")
        saved = json.loads((self.root / ".efw/components/project.revision.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["label"], "新版本")

    def test_project_adapter_can_use_instance_data_ports(self) -> None:
        descriptor = adapter("project.instance_sensor")
        descriptor["port_policy"] = "instance_data"
        result = components.save(str(self.root), descriptor)
        self.assertTrue(result["saved"])
        entry = next(item for item in result["components"] if item["id"] == "project.instance_sensor")
        self.assertEqual(entry["port_policy"], "instance_data")
        registry, diagnostics = load_registry(project_root=self.root)
        self.assertEqual(diagnostics, ())
        self.assertEqual(registry.get("project.instance_sensor").port_policy, "instance_data")

    def test_project_component_cannot_override_builtin(self) -> None:
        candidate = adapter("module")
        with self.assertRaises(ServiceError) as raised:
            components.save(str(self.root), candidate)
        self.assertEqual(raised.exception.code, "BAD_PARAMS")
        self.assertFalse((self.root / ".efw" / "components" / "module.json").exists())
        registry, _ = load_registry(project_root=self.root)
        self.assertEqual(registry.get("module").role, "structural")

    def test_project_component_cannot_inject_execution_semantics(self) -> None:
        candidate = adapter("project.bad")
        candidate["role"] = "algorithm"
        candidate.pop("binding_contract")
        candidate["implementation"] = "efw.pid"
        with self.assertRaises(ServiceError) as raised:
            components.save(str(self.root), candidate)
        self.assertEqual(raised.exception.code, "BAD_PARAMS")
        self.assertFalse((self.root / ".efw" / "components" / "project.bad.json").exists())

    def test_project_preset_cannot_extend_structural_component(self) -> None:
        with self.assertRaises(ServiceError) as raised:
            components.save(str(self.root), preset("project.bad_preset", "module"))
        self.assertEqual(raised.exception.code, "BAD_PARAMS")
        self.assertFalse((self.root / ".efw" / "components" / "project.bad_preset.json").exists())

    def test_project_adapter_can_declare_project_c_execution_sources(self) -> None:
        descriptor = adapter("project.project_c")
        descriptor["execution"] = {
            "kind": "project_c",
            "abi": "efw.binding.v1",
            "sources": ["src/components/project_c.c"],
            "headers": ["src/components/project_c.h"],
            "entrypoints": {"run": "project_c_run"},
        }
        result = components.save(str(self.root), descriptor)
        entry = next(item for item in result["components"] if item["id"] == "project.project_c")
        self.assertEqual(entry["execution_kind"], "project_c")
        self.assertEqual(entry["execution"]["sources"], ["src/components/project_c.c"])
        registry, diagnostics = load_registry(project_root=self.root)
        self.assertEqual(diagnostics, ())
        self.assertEqual(registry.get("project.project_c").execution_kind, "project_c")
        self.assertIn("src/components/project_c.c", source_paths(self.root, MODEL, registry))

    def test_structured_project_c_entrypoints_round_trip(self) -> None:
        descriptor = adapter("project.structured")
        descriptor["outputs"].append({"name": "feedback", "channel": "data", "value_type": "f32"})
        descriptor["binding_contract"]["run_returns"] = ["void", "status", "value"]
        descriptor["execution"] = {
            "kind": "project_c",
            "abi": "efw.binding.v1",
            "sources": ["src/components/structured.c"],
            "entrypoints": {
                "init": {
                    "function": "motor_init",
                    "args": [
                        {"param": 0, "source": {"kind": "context"}},
                        {"param": 1, "source": {"kind": "prop", "name": "scale"}},
                    ],
                    "returns": {"kind": "status"},
                },
                "run": {
                    "function": "motor_run",
                    "args": [
                        {"param": 0, "source": {"kind": "port", "name": "target"}},
                        {"param": 1, "source": {"kind": "prop", "name": "scale"}},
                        {"param": 2, "source": {"kind": "output", "port": "feedback"}},
                    ],
                    "returns": {"kind": "value", "port": "feedback"},
                },
                "stop": {
                    "function": "motor_stop",
                    "args": [{"param": 0, "source": {"kind": "prop", "name": "scale"}}],
                    "returns": {"kind": "void"},
                },
            },
        }
        result = components.save(str(self.root), descriptor)
        entry = next(item for item in result["components"] if item["id"] == "project.structured")
        self.assertEqual(entry["execution"]["entrypoints"]["run"]["args"][2]["source"], {"kind": "output", "port": "feedback"})
        saved = json.loads((self.root / ".efw/components/project.structured.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["execution"]["entrypoints"], descriptor["execution"]["entrypoints"])
        registry, diagnostics = load_registry(project_root=self.root)
        self.assertEqual(diagnostics, ())
        self.assertEqual(registry.get("project.structured").execution_kind, "project_c")

    def test_structured_project_c_entrypoint_rejects_event_port_argument(self) -> None:
        descriptor = adapter("project.bad_entrypoint")
        descriptor["execution"] = {
            "kind": "project_c",
            "abi": "efw.binding.v1",
            "sources": ["src/components/structured.c"],
            "entrypoints": {
                "run": {
                    "function": "motor_run",
                    "args": [{"param": 0, "source": {"kind": "port", "name": "run"}}],
                    "returns": {"kind": "void"},
                },
            },
        }
        with self.assertRaises(ServiceError) as raised:
            components.save(str(self.root), descriptor)
        self.assertEqual(raised.exception.code, "BAD_PARAMS")

    def test_project_c_execution_rejects_path_escape(self) -> None:
        descriptor = adapter("project.bad_project_c")
        descriptor["execution"] = {
            "kind": "project_c",
            "abi": "efw.binding.v1",
            "sources": ["src/../evil.c"],
        }
        with self.assertRaises(ServiceError) as raised:
            components.save(str(self.root), descriptor)
        self.assertEqual(raised.exception.code, "BAD_PARAMS")

    def test_project_algorithm_can_reference_trusted_efw_implementation(self) -> None:
        descriptor = json.loads(
            (REPO / "component_registry/algorithms/control.pid.json").read_text(encoding="utf-8")
        )
        descriptor["id"] = "project.pid"
        descriptor.pop("implementation", None)
        descriptor["implementation_ref"] = "efw.pid"
        result = components.save(str(self.root), descriptor)
        self.assertTrue(result["saved"])
        entry = next(item for item in result["components"] if item["id"] == "project.pid")
        self.assertEqual(entry["role"], "algorithm")
        self.assertEqual(entry["execution_kind"], "runtime_algorithm")
        self.assertEqual(entry["implementation"], "efw.pid")
        self.assertEqual(entry["implementation_ref"], "efw.pid")
        registry, diagnostics = load_registry(project_root=self.root)
        self.assertEqual(diagnostics, ())
        self.assertEqual(registry.get("project.pid").implementation, "efw.pid")

    def test_project_algorithm_cannot_reference_unknown_implementation(self) -> None:
        descriptor = json.loads(
            (REPO / "component_registry/algorithms/control.pid.json").read_text(encoding="utf-8")
        )
        descriptor["id"] = "project.unknown_algorithm"
        descriptor.pop("implementation", None)
        descriptor["implementation_ref"] = "efw.not_registered"
        with self.assertRaises(ServiceError) as raised:
            components.save(str(self.root), descriptor)
        self.assertEqual(raised.exception.code, "BAD_PARAMS")
        self.assertFalse((self.root / ".efw" / "components" / "project.unknown_algorithm.json").exists())

    def test_project_adapter_runs_through_check_and_codegen(self) -> None:
        components.save(str(self.root), sensor_adapter())
        model = json.loads((REPO / "schemas/fixtures/sensor_demo.efw.json").read_text(encoding="utf-8"))
        sensor = next(item for item in model["components"] if item["id"] == "sensor")
        sensor["type"] = "project.sensor"
        content = "float read_sensor(void) { return 0.0f; }\nvoid write_value(float value) { (void)value; }\n"
        source = SourceFile(
            path="src/sensing/sensor.c",
            sha256=sha256_hex(content.encode("utf-8")),
            content=content,
        )
        facts = (
            FunctionFact(
                name="read_sensor",
                path=source.path,
                line=1,
                return_type="float",
                params=(),
                confidence="verified",
                definition=True,
            ),
            FunctionFact(
                name="write_value",
                path=source.path,
                line=2,
                return_type="void",
                params=("float",),
                confidence="verified",
                definition=True,
            ),
        )
        index = build_index((source,), facts, "build-hash")
        registry, diagnostics = load_registry(project_root=self.root)
        self.assertEqual(diagnostics, ())
        snapshot = ProjectSnapshot(
            model=model,
            model_revision="rev-1",
            sources=(source,),
            source_index=index,
            profile={"kind": "host", "profile": "host_default"},
            runtime_source_hash="runtime-hash",
            registry=registry,
        )
        checked = check_project(snapshot)
        self.assertTrue(checked.ok, msg="\n".join(item.message for item in checked.diagnostics))
        self.assertEqual(
            checked.plan["initialization"]["modules"][0]["binding_order"], ["sensor", "output"]
        )
        compiled = compile_project(snapshot)
        self.assertTrue(compiled.ok, msg="\n".join(item.message for item in compiled.diagnostics))
        app = {item.name: item.content for item in compiled.artifacts}["generated/efw_app.c"]
        self.assertIn("read_sensor", app)

    def test_component_check_is_read_only_for_unsaved_contract(self) -> None:
        descriptor = adapter("project.check_only")
        result = components.check(str(self.root), descriptor)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "contract-only")
        self.assertFalse((self.root / ".efw" / "components" / "project.check_only.json").exists())

    def test_component_check_verifies_unsaved_project_c_entrypoint(self) -> None:
        source_path = self.root / "src" / "components" / "check.c"
        source_path.parent.mkdir(parents=True)
        source_path.write_text("float check_run(void) { return 0.0f; }\n", encoding="utf-8")
        descriptor = sensor_adapter()
        descriptor["id"] = "project.check_c"
        descriptor["execution"] = {
            "kind": "project_c",
            "abi": "efw.binding.v1",
            "sources": ["src/components/check.c"],
            "entrypoints": {
                "run": {
                    "function": "check_run",
                    "args": [],
                    "returns": {"kind": "value", "port": "value"},
                },
            },
        }
        result = components.check(str(self.root), descriptor)
        self.assertTrue(result["ok"], msg=json.dumps(result["diagnostics"], ensure_ascii=False))
        self.assertEqual(result["status"], "implementation-ready")
        self.assertFalse((self.root / ".efw" / "components" / "project.check_c.json").exists())

        descriptor = sensor_adapter()
        descriptor["id"] = "project.sensor_c"
        descriptor["binding_contract"]["context_allowed"] = True
        descriptor["execution"] = {
            "kind": "project_c",
            "abi": "efw.binding.v1",
            "sources": ["src/sensing/sensor.c"],
            "entrypoints": {"run": "read_sensor"},
        }
        components.save(str(self.root), descriptor)
        model = json.loads((REPO / "schemas/fixtures/sensor_demo.efw.json").read_text(encoding="utf-8"))
        sensor = next(item for item in model["components"] if item["id"] == "sensor")
        sensor["type"] = "project.sensor_c"
        sensor.pop("bindings")
        sensor["context"] = {"c_type": "sensor_context_t", "header": "src/sensing/sensor.h"}
        content = "float read_sensor(void) { return 0.0f; }\n"
        source = SourceFile(
            path="src/sensing/sensor.c",
            sha256=sha256_hex(content.encode("utf-8")),
            content=content,
        )
        index = build_index(
            (source,),
            (FunctionFact(
                name="read_sensor",
                path=source.path,
                line=1,
                return_type="float",
                params=(),
                confidence="verified",
                definition=True,
            ),
            FunctionFact(
                name="write_value",
                path=source.path,
                line=2,
                return_type="void",
                params=("float",),
                confidence="verified",
                definition=True,
            ),
            ),
            "build-hash",
        )
        registry, diagnostics = load_registry(project_root=self.root)
        self.assertEqual(diagnostics, ())
        snapshot = ProjectSnapshot(
            model=model,
            model_revision="rev-1",
            sources=(source,),
            source_index=index,
            profile={"kind": "host", "profile": "host_default"},
            runtime_source_hash="runtime-hash",
            registry=registry,
        )
        checked = check_project(snapshot)
        self.assertTrue(checked.ok, msg="\n".join(item.message for item in checked.diagnostics))
        self.assertEqual(
            next(item for item in checked.graph.bindings if item["node_id"] == "sensor")["binding"]["function"],
            "read_sensor",
        )
        compiled = compile_project(snapshot)
        self.assertTrue(compiled.ok, msg="\n".join(item.message for item in compiled.diagnostics))
        app = {item.name: item.content for item in compiled.artifacts}["generated/efw_app.c"]
        self.assertIn("read_sensor", app)
        self.assertEqual(
            next(
                step["op"]
                for task in compiled.plan["tasks"]
                for step in task["steps"]
                if step["node_id"] == "sensor"
            ),
            {"kind": "call", "binding_phase": "run"},
        )

    def test_delete_refuses_to_break_dependents(self) -> None:
        components.save(str(self.root), adapter())
        components.save(str(self.root), preset())
        with self.assertRaises(ServiceError) as raised:
            components.delete(str(self.root), "project.motor")
        self.assertEqual(raised.exception.code, "BAD_PARAMS")
        self.assertTrue((self.root / ".efw" / "components" / "project.motor.json").is_file())
        result = components.delete(str(self.root), "project.motor_fast")
        self.assertTrue(result["deleted"])
        result = components.delete(str(self.root), "project.motor")
        self.assertTrue(result["deleted"])
        self.assertFalse((self.root / ".efw" / "components" / "project.motor.json").exists())


if __name__ == "__main__":
    unittest.main()
