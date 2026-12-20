"""执行 Provider 能力表回归测试。"""
from __future__ import annotations

import unittest

from efw_studio.compiler.providers import (
    ALGORITHM_PROVIDER,
    BINDING_PROVIDER,
    BRANCH_PROVIDER,
    POLL_PROVIDER,
    PUBLISH_PROVIDER,
    binding_provider_for_kind,
    provider_for_node,
)


class ProviderRegistryTest(unittest.TestCase):
    def test_project_binding_and_project_c_share_binding_provider(self) -> None:
        project_binding = {"execution_kind": "project_binding"}
        project_c = {"execution_kind": "project_c"}

        self.assertIs(provider_for_node(project_binding), BINDING_PROVIDER)
        self.assertIs(provider_for_node(project_c), BINDING_PROVIDER)
        self.assertIs(binding_provider_for_kind("project_binding"), BINDING_PROVIDER)
        self.assertIs(binding_provider_for_kind("project_c"), BINDING_PROVIDER)
        self.assertEqual(BINDING_PROVIDER.plan_op(project_c), {"kind": "call", "binding_phase": "run"})

    def test_algorithm_provider_requires_supported_implementation(self) -> None:
        node = {"execution_kind": "runtime_algorithm", "implementation": "efw.pid"}
        self.assertIs(provider_for_node(node), ALGORITHM_PROVIDER)
        self.assertEqual(
            ALGORITHM_PROVIDER.plan_op(node),
            {"kind": "algorithm", "implementation": "efw.pid"},
        )
        self.assertIsNone(
            provider_for_node({"execution_kind": "runtime_algorithm", "implementation": "efw.unknown"})
        )

    def test_primitive_providers_keep_operations_specific(self) -> None:
        branch = {"id": "gate", "type": "logic.if", "execution_kind": "runtime_primitive"}
        publisher = {
            "id": "publish",
            "type": "event.publisher",
            "execution_kind": "runtime_primitive",
            "props": {"topic_ref": "topic"},
        }
        subscriber = {
            "id": "subscribe",
            "type": "event.subscriber",
            "execution_kind": "runtime_primitive",
            "props": {"topic_ref": "topic"},
        }
        self.assertIs(provider_for_node(branch), BRANCH_PROVIDER)
        self.assertEqual(BRANCH_PROVIDER.plan_op(branch)["kind"], "branch")
        self.assertIs(provider_for_node(publisher), PUBLISH_PROVIDER)
        self.assertEqual(PUBLISH_PROVIDER.plan_op(publisher), {"kind": "publish", "topic_id": "topic"})
        self.assertIs(provider_for_node(subscriber), POLL_PROVIDER)
        self.assertEqual(
            POLL_PROVIDER.plan_op(subscriber),
            {"kind": "poll", "topic_id": "topic", "inbox_id": "inbox/subscribe"},
        )


    def test_unknown_and_structural_execution_kinds_have_no_fallback(self) -> None:
        self.assertIsNone(provider_for_node({"execution_kind": "runtime_native"}))
        self.assertIsNone(provider_for_node({"execution_kind": "runtime_primitive", "type": "future.primitive"}))
        self.assertIsNone(provider_for_node({"execution_kind": "contract_only"}))
        self.assertIsNone(provider_for_node({"execution_kind": "runtime_future"}))

    def test_provider_matches_execution_kind_not_role(self) -> None:
        node = {"role": "algorithm", "execution_kind": "project_c"}
        self.assertIs(provider_for_node(node), BINDING_PROVIDER)


if __name__ == "__main__":
    unittest.main()
