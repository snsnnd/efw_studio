"""协议清单与 Service 方法表必须同源。"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from efw_studio.fsutil import ServiceError
from efw_studio.protocol import API_VERSION, METHODS, SPECS, V2_METHODS, validate_params
from efw_studio.service import Service

REPO = Path(__file__).resolve().parents[2]


class ProtocolTest(unittest.TestCase):
    def test_protocol_json_matches_manifest(self) -> None:
        payload = json.loads((REPO / "protocol.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["api_version"], API_VERSION)
        self.assertEqual(payload["methods"], list(METHODS))
        self.assertEqual(payload["signatures"], {spec.name: spec.as_dict() for spec in SPECS})

    def test_service_table_matches_manifest(self) -> None:
        result = Service().dispatch("service.capabilities", {})
        self.assertEqual(result["api_version"], API_VERSION)
        self.assertEqual(result["methods"], list(V2_METHODS))

    def test_parameter_shapes_are_validated(self) -> None:
        self.assertEqual(validate_params("file.read", {"path": "/p", "name": "a.c"}), [])
        self.assertIn("缺少参数：name", validate_params("file.read", {"path": "/p"}))
        self.assertIn("未知参数：bogus", validate_params("file.read", {"path": "/p", "name": "a.c", "bogus": 1}))
        self.assertIn("参数 path 应为 string", validate_params("file.read", {"path": 1, "name": "a.c"}))
        self.assertEqual(
            validate_params("generate.v2.commit", {"path": "/p", "token": "t", "operation_id": "op-1"}),
            [],
        )

    def test_build_and_target_rpc_do_not_accept_variant_or_make_overrides(self) -> None:
        for method in ("build.run", "target.inspect", "target.flash.plan", "target.debug.plan"):
            for name, value in (("variant", "lcd_diag"), ("make_args", ["flash"]),
                                ("build_dir", "hidden"), ("artifact_path", "hidden.bin")):
                with self.subTest(method=method, parameter=name):
                    params = {"path": "/unused", name: value}
                    self.assertTrue(validate_params(method, params))
                    with self.assertRaises(ServiceError) as raised:
                        Service().dispatch(method, params)
                    self.assertEqual(raised.exception.code, "BAD_PARAMS")
        self.assertEqual(validate_params("target.flash.plan", {
            "path": "/p", "artifact": "build/fw.bin", "allow_unmanifested": True, "reason": "reviewed candidate",
        }), [])
        self.assertEqual(validate_params("target.debug.plan", {"path": "/p", "artifact": "build/fw.elf"}), [])

    def test_dispatch_rejects_bad_shapes_before_calling(self) -> None:
        with self.assertRaises(ServiceError) as raised:
            Service().dispatch("generate.v2.preview", {"path": 1})
        self.assertEqual(raised.exception.code, "BAD_PARAMS")
        with self.assertRaises(ServiceError) as raised:
            Service().dispatch("service.capabilities", {"bogus": True})
        self.assertEqual(raised.exception.code, "BAD_PARAMS")


if __name__ == "__main__":
    unittest.main()
