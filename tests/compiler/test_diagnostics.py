"""M1 诊断与摘要：结构错误码映射、JCS 规范化、语义摘要边界。"""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from efw_studio.compiler import canonical, schema
from efw_studio.compiler.api import CompileOptions, SourceFile

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "schemas" / "fixtures" / "sensor_demo.efw.json"


def fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def codes(diagnostics) -> list[str]:
    return [item.code for item in diagnostics]


def find(diagnostics, code: str):
    for item in diagnostics:
        if item.code == code:
            return item
    raise AssertionError(f"缺少 {code}：{[i.code for i in diagnostics]}")


class ModelStructureTest(unittest.TestCase):
    def test_fixture_has_no_diagnostics(self) -> None:
        self.assertEqual(schema.validate_model(fixture()), ())

    def test_v1_model_reports_unsupported_version(self) -> None:
        model = fixture()
        model["version"] = 1
        diagnostics = schema.validate_model(model)
        self.assertEqual(codes(diagnostics), ["EFW0100"])
        self.assertEqual(diagnostics[0].location.json_pointer, "/version")

    def test_unknown_execution_field_reports_efw0102(self) -> None:
        model = fixture()
        model["components"][1]["slow_mode"] = True
        diagnostics = schema.validate_model(model)
        diagnostic = find(diagnostics, "EFW0102")
        self.assertTrue(diagnostic.location.json_pointer.startswith("/components/"))
        self.assertTrue(diagnostic.location.json_pointer.endswith("/slow_mode"))
        self.assertEqual(diagnostic.location.node_id, "sample_tick")
        self.assertEqual(diagnostic.level, "error")
        self.assertEqual(diagnostic.phase, "schema")

    def test_role_constraint_reports_efw0101_with_node_id(self) -> None:
        model = fixture()
        model["components"][0]["bindings"] = {
            "run": {"function": "read_sensor", "args": [], "returns": {"kind": "void"}}
        }
        diagnostic = find(schema.validate_model(model), "EFW0101")
        self.assertEqual(diagnostic.location.node_id, "sensing")

    def test_missing_required_field_is_located_at_root(self) -> None:
        model = fixture()
        del model["tick_ms"]
        diagnostic = schema.validate_model(model)[0]
        self.assertEqual(diagnostic.code, "EFW0101")
        self.assertEqual(diagnostic.location.json_pointer, "/")

    def test_non_finite_number_rejected(self) -> None:
        model = fixture()
        model["components"][1]["props"]["period_ms"] = float("nan")
        diagnostic = schema.validate_model(model)[0]
        self.assertEqual(diagnostic.code, "EFW0101")
        self.assertEqual(diagnostic.reason, "number-not-finite")
        self.assertEqual(diagnostic.location.node_id, "sample_tick")

    def test_integer_beyond_safe_range_rejected(self) -> None:
        model = fixture()
        model["tick_ms"] = 2**53
        diagnostic = schema.validate_model(model)[0]
        self.assertEqual(diagnostic.reason, "integer-not-safe")

    def test_non_object_model_rejected(self) -> None:
        self.assertEqual(codes(schema.validate_model([1, 2])), ["EFW0101"])

    def test_diagnostic_id_is_stable_under_array_reorder(self) -> None:
        model = fixture()
        model["components"][1]["slow_mode"] = True
        before = find(schema.validate_model(model), "EFW0102")
        reordered = copy.deepcopy(model)
        reordered["components"].reverse()
        after = find(schema.validate_model(reordered), "EFW0102")
        self.assertEqual(before.id, after.id)
        self.assertEqual(before.location.node_id, after.location.node_id)
        self.assertNotEqual(before.location.json_pointer, after.location.json_pointer)


class ResolvedGraphStructureTest(unittest.TestCase):
    def graph(self) -> dict:
        return {
            "version": 1,
            "nodes": [
                {
                    "id": "sensor",
                    "type": "sensor.custom",
                    "role": "adapter",
                    "parent": "sensing",
                    "task_id": "task/sensing/sample_tick",
                    "props": {},
                    "inputs": [
                        {
                            "name": "run",
                            "label": "执行",
                            "channel": "event",
                            "value_type": "void",
                            "required": True,
                        }
                    ],
                    "outputs": [
                        {
                            "name": "value",
                            "label": "数据",
                            "channel": "data",
                            "value_type": "f32",
                            "required": False,
                            "slot_id": "slot/sensor/value",
                        }
                    ],
                    "binding_status": "valid",
                }
            ],
            "bindings": [
                {
                    "node_id": "sensor",
                    "phase": "run",
                    "binding": {
                        "function": "read_sensor",
                        "args": [],
                        "returns": {"kind": "value", "port": "value"},
                    },
                    "signature": {"return_type": "float", "params": []},
                    "signature_hash": "0" * 64,
                    "headers": ["sensing/sensor.h"],
                }
            ],
            "contexts": [],
            "records": [],
            "slots": [],
            "topics": [],
            "tasks": [],
        }

    def test_minimal_graph_is_valid(self) -> None:
        self.assertEqual(schema.validate_resolved_graph(self.graph()), ())

    def test_unknown_ir_field_rejected(self) -> None:
        graph = self.graph()
        graph["nodes"][0]["x"] = 120
        diagnostics = schema.validate_resolved_graph(graph)
        self.assertEqual(codes(diagnostics), ["EFW0101"])
        self.assertIn("/nodes/0/x", diagnostics[0].location.json_pointer)


class CanonicalTest(unittest.TestCase):
    def test_jcs_sorts_keys_without_spaces(self) -> None:
        self.assertEqual(canonical.jcs({"b": 1, "a": [True, None]}), b'{"a":[true,null],"b":1}')

    def test_jcs_maps_negative_zero_to_zero(self) -> None:
        self.assertEqual(canonical.jcs(-0.0), b"0")

    def test_request_hash_ignores_key_order_only(self) -> None:
        model = fixture()
        same = {key: model[key] for key in reversed(list(model))}
        self.assertEqual(canonical.request_hash(model), canonical.request_hash(same))
        reordered = copy.deepcopy(model)
        reordered["components"].reverse()
        self.assertNotEqual(canonical.request_hash(model), canonical.request_hash(reordered))

    def test_semantic_hash_ignores_collection_order_and_extensions(self) -> None:
        model = fixture()
        reordered = copy.deepcopy(model)
        reordered["components"].reverse()
        reordered["links"].reverse()
        reordered["extensions"] = {"acme.layout": {"note": "ignored"}}
        self.assertEqual(canonical.semantic_hash(model), canonical.semantic_hash(reordered))

    def test_semantic_hash_applies_read_default(self) -> None:
        model = fixture()
        implicit = copy.deepcopy(model)
        del implicit["links"][1]["read"]
        self.assertEqual(canonical.semantic_hash(model), canonical.semantic_hash(implicit))

    def test_semantic_hash_changes_with_semantics(self) -> None:
        model = fixture()
        changed = copy.deepcopy(model)
        changed["components"][1]["props"]["period_ms"] = 20
        self.assertNotEqual(canonical.semantic_hash(model), canonical.semantic_hash(changed))

    def test_canonical_rejects_unsupported_numbers(self) -> None:
        for value in (float("nan"), float("inf"), 2**53, {"a": object()}):
            with self.subTest(value=repr(value)):
                with self.assertRaises(canonical.CanonicalError):
                    canonical.jcs(value)

    def test_sources_hash_is_order_independent(self) -> None:
        one = SourceFile(path="src/a.c", sha256="a" * 64, content="")
        two = SourceFile(path="src/b.c", sha256="b" * 64, content="")
        self.assertEqual(canonical.sources_hash((one, two)), canonical.sources_hash((two, one)))

    def test_input_fingerprint_tracks_registry_profile_and_options(self) -> None:
        semantic = canonical.semantic_hash(fixture())
        sources = canonical.sources_hash(())
        base = dict(
            sources_sha256=sources,
            registry_hash="r" * 64,
            profile_hash="p" * 64,
            runtime_source_hash="s" * 64,
            effective_build_hash="b" * 64,
        )
        fingerprint = canonical.input_fingerprint(semantic, **base)
        self.assertNotEqual(
            fingerprint,
            canonical.input_fingerprint(semantic, **{**base, "registry_hash": "x" * 64}),
        )
        self.assertNotEqual(
            fingerprint,
            canonical.input_fingerprint(semantic, **base, options=CompileOptions(optimize_slots=True)),
        )
        self.assertEqual(
            fingerprint, canonical.input_fingerprint(semantic, **base, options=CompileOptions())
        )


if __name__ == "__main__":
    unittest.main()
