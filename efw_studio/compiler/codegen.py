"""Host C 代码生成：只消费已验证的 ResolvedGraph 与 ExecutionPlan（§11、§17.3）。

边界：
- 不读模型、不重排执行顺序、不生成第二套 config；所有时序来自 plan。
- 有 error 时不返回任何产物；产物内容只依赖 graph/plan/指纹，字节级可复现。
- 槽位与 topic 载荷支持标量与 `types[]` 声明的 record；绑定参数支持每实例静态 context。
"""
from __future__ import annotations

import json
import re
from typing import Mapping

from efw_studio.compiler.api import (
    EFW0210,
    EFW0301,
    EFW0340,
    Artifact,
    BuildInputs,
    Diagnostic,
    DiagnosticLocation,
    sort_diagnostics,
)
from efw_studio.compiler.canonical import sha256_hex
from efw_studio.compiler.resolve import ResolvedGraph
from efw_studio.compiler.providers import algorithm_implementation, provider_for_node
# The Host backend owns the canonical implementation; keep the old import path
# working for existing callers and tests.
from efw_studio.platform.host import _safe_relative

MODEL_FILE = "efw.json"
GENERATOR = "efw-studio/compiler"
SCALAR_C = {
    "bool": "bool",
    "i8": "int8_t",
    "u8": "uint8_t",
    "i16": "int16_t",
    "u16": "uint16_t",
    "i32": "int32_t",
    "u32": "uint32_t",
    "f32": "float",
}
CRITICALITY = {"best_effort": "EFW_MODULE_CRITICALITY_BEST_EFFORT", "normal": "EFW_MODULE_CRITICALITY_NORMAL", "safety": "EFW_MODULE_CRITICALITY_SAFETY"}
OVERRUN = {"record": "EFW_MODULE_OVERRUN_RECORD", "skip_next": "EFW_MODULE_OVERRUN_SKIP_NEXT", "fail_tick": "EFW_MODULE_OVERRUN_FAIL_TICK"}
CALLBACK_FAILURE = {"fail_tick": "EFW_MODULE_CALLBACK_FAILURE_FAIL_TICK", "pause_task": "EFW_MODULE_CALLBACK_FAILURE_PAUSE_TASK", "record": "EFW_MODULE_CALLBACK_FAILURE_RECORD"}


def _normalize_c_type(text: str) -> str:
    tokens = str(text).replace("*", " * ").split()
    return " ".join(token for token in tokens if token not in {"const", "volatile"})


def _prop_literal(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value!r}f"
    return str(int(value))


class _Codegen:
    def __init__(self, graph: ResolvedGraph, plan: Mapping[str, object], input_fingerprint: str):
        self.graph = graph
        self.plan = plan
        self.input_fingerprint = input_fingerprint
        self.diagnostics: list[Diagnostic] = []
        self.nodes: dict[str, dict] = {node["id"]: node for node in graph.nodes}
        self.slots: dict[str, dict] = {slot["id"]: slot for slot in graph.slots}
        self.records: dict[str, dict] = {record["id"]: record for record in graph.records}
        self.bindings: dict[tuple[str, str], dict] = {
            (entry["node_id"], entry["phase"]): entry for entry in graph.bindings
        }
        self.contexts: dict[str, dict] = {entry["node_id"]: entry for entry in graph.contexts}
        self.topics: dict[str, dict] = {channel["id"]: channel for channel in plan["channels"]}
        self.graph_topics: dict[str, dict] = {topic["id"]: topic for topic in graph.topics}
        self.inboxes: dict[str, dict] = {
            inbox["id"]: inbox for task in plan["tasks"] for inbox in task["inboxes"]
        }
        self.machines: list[dict] = []
        for task in plan["tasks"]:
            for region in task["state_regions"]:
                self.machines.append(
                    {
                        "module": task["module"],
                        "region": region,
                        "index": len(self.machines),
                        "name": region["id"].split("/")[-1],
                    }
                )
        self.module_machines: dict[str, list[dict]] = {}
        for machine in self.machines:
            self.module_machines.setdefault(machine["module"], []).append(machine)

    def error(self, code: str, message: str, hint: str, reason: str, node_id: str | None = None) -> None:
        self.diagnostics.append(
            Diagnostic(
                code=code,
                level="error",
                phase="codegen",
                message=message,
                hint=hint,
                location=DiagnosticLocation(file=MODEL_FILE, node_id=node_id),
                subject=f"component:{node_id}" if node_id else "generator",
                reason=reason,
            )
        )

    # ---- 入口 -------------------------------------------------------------
    def generate(self) -> tuple[Artifact, ...]:
        self._check_slots()
        self._check_contexts()
        self._check_channels()
        slots_h = self._slots_header()
        slots_c = self._slots_source()
        app_c = self._app_source()
        header = self._app_header()
        ir = self._json_artifact("generated/blueprint.ir.json", self.graph.as_dict())
        schedule = self._json_artifact("generated/schedule.json", self.plan)
        if self.diagnostics:
            return ()
        return (
            self._artifact("generated/efw_generated.h", header),
            self._artifact("generated/efw_app.c", app_c),
            self._artifact("generated/efw_slots.h", slots_h),
            self._artifact("generated/efw_slots.c", slots_c),
            ir,
            schedule,
        )

    def _artifact(self, name: str, content: str) -> Artifact:
        return Artifact(name=name, content=content, sha256=sha256_hex(content.encode("utf-8")))

    # ---- 类型 -------------------------------------------------------------
    def _c_type(self, value_type: object) -> str | None:
        if isinstance(value_type, str):
            if value_type in SCALAR_C:
                return SCALAR_C[value_type]
            if value_type.startswith("record:"):
                record = self.records.get(value_type.split(":", 1)[1])
                if record is not None:
                    return str(record["c_type"])
        return None

    def _record_headers(self) -> list[str]:
        headers = {
            str(record["header"])
            for record in self.records.values()
            if isinstance(record.get("header"), str) and record["header"]
        }
        return sorted(headers)

    def _context_headers(self) -> list[str]:
        return sorted(
            {
                str(entry["header"])
                for entry in self.contexts.values()
                if isinstance(entry.get("header"), str) and entry["header"]
            }
        )

    def _context_declarations(self) -> list[str]:
        lines: list[str] = []
        for node_id, entry in sorted(self.contexts.items()):
            initial = entry.get("initial")
            if not isinstance(initial, Mapping) or not initial:
                lines.append(f"static {entry['c_type']} efw_context_{node_id};")
                continue
            fields = entry.get("fields")
            parts = [
                f".{field['name']} = {self._initial_value(field['value_type'], initial[field['name']])}"
                for field in fields or ()
                if isinstance(field, Mapping) and field.get("name") in initial
            ]
            lines.append(f"static {entry['c_type']} efw_context_{node_id} = {{ {', '.join(parts)} }};")
        return lines

    def _algorithm_nodes(self) -> list[Mapping[str, object]]:
        return sorted(
            (
                node
                for node in self.nodes.values()
                if (provider := provider_for_node(node)) is not None
                and provider.operation == "algorithm"
            ),
            key=lambda node: str(node["id"]),
        )

    def _algorithm_headers(self) -> list[str]:
        return sorted(
            {
                spec.header
                for node in self._algorithm_nodes()
                if (spec := algorithm_implementation(node)) is not None
            }
        )

    def _number_prop(self, node: Mapping[str, object], name: str, default: float) -> float:
        props = node.get("props")
        value = props.get(name, default) if isinstance(props, Mapping) else default
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return default
        return float(value)

    def _float_literal(self, value: float) -> str:
        text = repr(float(value))
        if "." not in text and "e" not in text and "E" not in text:
            text += ".0"
        return f"{text}f"

    def _algorithm_window(self, node: Mapping[str, object]) -> int:
        value = self._number_prop(node, "window", 8.0)
        window = int(value)
        if window < 1 or window > 64 or window != value:
            self.error(
                EFW0340,
                f"算法节点 {node['id']} 的窗口大小必须是 1..64 的整数",
                "修正 window 属性",
                "algorithm-window",
                node_id=str(node["id"]),
            )
            return 1
        return window

    def _algorithm_declarations(self) -> list[str]:
        lines: list[str] = []
        for node in self._algorithm_nodes():
            spec = algorithm_implementation(node)
            if spec is None:
                continue
            renderer = spec.renderer
            node_id = str(node["id"])
            if renderer == "pid":
                lines.append(f"static efw_pid_t efw_algo_{node_id};")
            elif renderer == "moving_average":
                window = self._algorithm_window(node)
                lines.append(f"static float efw_algo_{node_id}_buffer[{window}u];")
                lines.append(f"static efw_moving_avg_t efw_algo_{node_id};")
        return lines

    def _algorithm_prepare(self) -> list[str]:
        lines: list[str] = []
        for node in self._algorithm_nodes():
            spec = algorithm_implementation(node)
            if spec is None:
                continue
            renderer = spec.renderer
            node_id = str(node["id"])
            if renderer == "pid":
                fields = (
                    ("kp", "kp", 1.0),
                    ("ki", "ki", 0.0),
                    ("kd", "kd", 0.0),
                    ("kff", "kff", 0.0),
                    ("integral_min", "integral_min", 0.0),
                    ("integral_max", "integral_max", 0.0),
                    ("out_min", "out_min", -100.0),
                    ("out_max", "out_max", 100.0),
                )
                for prop, field, default in fields:
                    lines.append(
                        f"    efw_algo_{node_id}.{field} = {self._float_literal(self._number_prop(node, prop, default))};"
                    )
                anti_windup = node.get("props", {}).get("anti_windup", False) if isinstance(node.get("props"), Mapping) else False
                lines.append(f"    efw_algo_{node_id}.anti_windup = {1 if anti_windup is True else 0}u;")
                lines.append(f"    efw_pid_reset(&efw_algo_{node_id});")
            elif renderer == "moving_average":
                window = self._algorithm_window(node)
                lines.append(f"    efw_algo_{node_id}.buffer = efw_algo_{node_id}_buffer;")
                lines.append(f"    efw_algo_{node_id}.capacity = {window}u;")
                lines.append(f"    efw_moving_avg_reset(&efw_algo_{node_id});")
        return lines

    def _initial_value(self, value_type: str, value: object) -> str:
        if value_type == "bool":
            return "true" if value else "false"
        if value_type.startswith("u"):
            return f"{int(value)}u"
        if value_type == "f32":
            text = repr(float(value))
            if "." not in text and "e" not in text and "E" not in text:
                text += ".0"
            return f"{text}f"
        return str(int(value))

    def _topic_hooks(self, topic: Mapping[str, object]) -> dict | None:
        resolved = self.graph_topics.get(str(topic["id"]))
        hooks = resolved.get("hooks") if resolved is not None else None
        return hooks if isinstance(hooks, Mapping) else None

    def _hook_call(self, hooks: Mapping[str, object], phase: str, argument: str) -> str | None:
        hook = hooks.get(phase)
        context = hooks.get("context")
        if not isinstance(hook, Mapping) or not isinstance(context, Mapping):
            return None
        return f"{hook['function']}({argument}, {context['accessor']}())"

    def _hook_prototypes(self) -> list[str]:
        lines: list[str] = []
        seen: set[str] = set()
        for topic_id in sorted(self.graph_topics):
            hooks = self.graph_topics[topic_id].get("hooks")
            if not isinstance(hooks, Mapping):
                continue
            for phase in ("publish", "subscribe"):
                hook = hooks.get(phase)
                if not isinstance(hook, Mapping) or hook["function"] in seen:
                    continue
                seen.add(hook["function"])
                signature = hook["signature"]
                params = ", ".join(signature["params"]) or "void"
                lines.append(f"extern {signature['return_type']} {hook['function']}({params});")
            context = hooks.get("context")
            if isinstance(context, Mapping) and context["accessor"] not in seen:
                seen.add(context["accessor"])
                lines.append(f"extern {context['c_type']} *{context['accessor']}(void);")
        return lines

    def _check_slots(self) -> None:
        for slot in self.graph.slots:
            if self._c_type(slot["value_type"]) is None:
                self.error(
                    EFW0340,
                    f"槽位 {slot['id']} 使用 {slot['value_type']}，没有可生成的 C 类型",
                    "改用标量或已在 types[] 声明的 record",
                    "slot-type-unsupported",
                    node_id=slot["owner"]["node"],
                )

    def _check_contexts(self) -> None:
        for node_id in sorted(self.contexts):
            entry = self.contexts[node_id]
            if not entry["c_type"] or not entry["header"]:
                self.error(
                    EFW0340,
                    f"节点 {node_id} 的 context 缺少 c_type/header",
                    "补齐实例 context 声明",
                    "context-invalid",
                    node_id=node_id,
                )

    def _check_channels(self) -> None:
        for topic_id in sorted(self.topics):
            topic = self.topics[topic_id]
            payload = topic["payload_type"]
            if payload != "void" and self._c_type(payload) is None:
                self.error(
                    EFW0340,
                    f"话题 {topic_id} 的载荷 {payload} 没有可生成的 C 类型",
                    "在 types[] 中声明 record，或改用标量/void",
                    "topic-payload-unsupported",
                )
        for inbox_id in sorted(self.inboxes):
            if self.inboxes[inbox_id]["topic_id"] not in self.topics:
                self.error(
                    EFW0340,
                    f"inbox {inbox_id} 引用了未生成的话题",
                    "检查 topic_ref 与根图路由",
                    "topic-not-found",
                )

    # ---- 话题存储 ---------------------------------------------------------
    def _topic_symbol(self, topic: Mapping[str, object]) -> str:
        return f"efw_topic_{topic['id']}"

    def _topic_buffer(self, topic: Mapping[str, object]) -> str:
        return f"{self._topic_symbol(topic)}_buffer"

    def _topic_item(self, topic: Mapping[str, object]) -> str:
        if topic["payload_type"] == "void":
            return "1u"
        c_type = self._c_type(topic["payload_type"])
        return f"sizeof({c_type})" if c_type else "1u"

    def _channel_declarations(self) -> list[str]:
        lines: list[str] = []
        for topic_id in sorted(self.topics):
            topic = self.topics[topic_id]
            symbol = self._topic_symbol(topic)
            capacity = 1 if topic["mode"] == "latest" else topic["capacity"]
            if topic["mode"] == "latest" and topic["payload_type"].startswith("record:"):
                c_type = self._c_type(topic["payload_type"])
                lines.append(
                    f'_Static_assert(sizeof({c_type}) <= 65535u, "record payload exceeds mailbox item size");'
                )
            lines.append(
                f"static uint8_t {self._topic_buffer(topic)}[{capacity}u * ({self._topic_item(topic)})];"
            )
            if topic["mode"] == "latest":
                lines.append(f"static efw_mailbox_t {symbol};")
            else:
                lines.append(f"static efw_spsc_channel_t {symbol};")
        for inbox_id in sorted(self.inboxes):
            inbox = self.inboxes[inbox_id]
            topic = self.topics.get(inbox["topic_id"])
            if topic is not None and topic["mode"] == "latest":
                lines.append(f"static efw_mailbox_reader_t efw_reader_{inbox['subscriber_id']};")
        return lines

    def _channel_prepare(self) -> list[str]:
        lines: list[str] = []
        for topic_id in sorted(self.topics):
            topic = self.topics[topic_id]
            symbol = self._topic_symbol(topic)
            buffer = self._topic_buffer(topic)
            if topic["mode"] == "latest":
                lines.append(
                    f"    status = efw_mailbox_init_owned(&{symbol}, {buffer}, "
                    f"(uint16_t)sizeof({buffer}), &{symbol}, &{symbol});"
                )
            else:
                lines.append(
                    f"    status = efw_spsc_channel_init_owned(&{symbol}, {buffer}, "
                    f"(uint32_t)({self._topic_item(topic)}), {topic['capacity']}u, "
                    f"&{symbol}, &{symbol}, &{symbol});"
                )
            lines.append("    if (status != EFW_OK)")
            lines.append("    {")
            lines.append("        return status;")
            lines.append("    }")
        for inbox_id in sorted(self.inboxes):
            inbox = self.inboxes[inbox_id]
            topic = self.topics.get(inbox["topic_id"])
            if topic is None or topic["mode"] != "latest":
                continue
            reader = f"efw_reader_{inbox['subscriber_id']}"
            lines.append(f"    status = efw_mailbox_reader_init_owned(&{reader}, &{reader});")
            lines.append("    if (status != EFW_OK)")
            lines.append("    {")
            lines.append("        return status;")
            lines.append("    }")
        return lines

    # ---- 状态机 -----------------------------------------------------------
    def _machine_symbol(self, machine: Mapping[str, object]) -> str:
        return f"efw_state_{machine['module']}_{machine['name']}"

    def _machine_pending(self, machine: Mapping[str, object]) -> str:
        return f"efw_state_pending_{machine['module']}_{machine['name']}"

    def _state_const(self, machine: Mapping[str, object], state: object) -> str:
        return f"EFW_STATE_{machine['module']}_{machine['name']}_{state}".upper()

    def _state_step(self, machine: Mapping[str, object]) -> str:
        return f"efw_state_step_{machine['module']}_{machine['name']}"

    def _state_declarations(self) -> list[str]:
        lines: list[str] = []
        for machine in self.machines:
            region = machine["region"]
            enum = f"efw_state_enum_{machine['module']}_{machine['name']}"
            lines.append("typedef enum")
            lines.append("{")
            for state in region["states"]:
                index = region["states"].index(state)
                lines.append(f"    {self._state_const(machine, state)} = {index},")
            lines.append(f"}} {enum};")
            lines.append(
                f"static {enum} {self._machine_symbol(machine)} = "
                f"{self._state_const(machine, region['initial_state'])};"
            )
            lines.append(f"static volatile uint32_t {self._machine_pending(machine)};")
            lines.append("")
        return lines

    def _state_step_source(self, machine: Mapping[str, object]) -> list[str]:
        region = machine["region"]
        symbol = self._machine_symbol(machine)
        pending = self._machine_pending(machine)
        lines = [
            f"static void {self._state_step(machine)}(void)",
            "{",
            "    uint32_t pending;",
            "    efw_platform_critical_state_t critical;",
            "",
            "    critical = efw_platform_critical_enter();",
            f"    pending = {pending};",
            f"    {pending} = 0u;",
            "    efw_platform_memory_barrier();",
            "    efw_platform_critical_exit(critical);",
            "",
            f"    switch ({symbol})",
            "    {",
        ]
        for state in region["states"]:
            transitions = [item for item in region["transitions"] if item["from"] == state]
            lines.append(f"    case {self._state_const(machine, state)}:")
            for position, transition in enumerate(transitions):
                keyword = "if" if position == 0 else "else if"
                event = transition["event"]
                if event is None:
                    condition = "1"
                else:
                    bit = region["events"].index(event)
                    condition = f"(pending & (1u << {bit}u)) != 0u"
                lines.append(f"        {keyword} ({condition})")
                lines.append("        {")
                lines.append(
                    f"            {symbol} = {self._state_const(machine, transition['to'])};"
                )
                if event is not None:
                    bit = region["events"].index(event)
                    lines.append(f"            pending &= ~(1u << {bit}u);")
                lines.append("        }")
            lines.append("        break;")
        lines.extend(
            [
                "    default:",
                "        break;",
                "    }",
                "",
                "    if (pending != 0u)",
                "    {",
                "        critical = efw_platform_critical_enter();",
                f"        {pending} |= pending;",
                "        efw_platform_memory_barrier();",
                "        efw_platform_critical_exit(critical);",
                "    }",
                "}",
                "",
            ]
        )
        return lines

    def _state_services(self) -> list[str]:
        lines: list[str] = []
        lines.extend(
            [
                "uint16_t efw_generated_state_current(uint16_t machine_index)",
                "{",
                "    switch (machine_index)",
                "    {",
            ]
        )
        for machine in self.machines:
            lines.append(
                f"    case {machine['index']}u: return (uint16_t){self._machine_symbol(machine)};"
            )
        lines.extend(["    default: return UINT16_MAX;", "    }", "}", ""])
        lines.extend(
            [
                "efw_status_t efw_generated_state_post(uint16_t machine_index, uint16_t event_index)",
                "{",
                "    efw_platform_critical_state_t critical;",
                "    if (efw_lifecycle_get_state() != EFW_LIFECYCLE_RUNNING) return EFW_ERR_INVALID_STATE;",
                "    if (efw_platform_is_initialized() && efw_platform_in_isr())",
                "    {",
                "        return EFW_ERR_INVALID_STATE;",
                "    }",
                "    switch (machine_index)",
                "    {",
            ]
        )
        for machine in self.machines:
            region = machine["region"]
            lines.append(f"    case {machine['index']}u:")
            lines.append(f"        if (event_index >= {len(region['events'])}u) return EFW_ERR_RANGE;")
            lines.append("        critical = efw_platform_critical_enter();")
            lines.append(
                f"        {self._machine_pending(machine)} |= (1u << event_index);"
            )
            lines.append("        efw_platform_memory_barrier();")
            lines.append("        efw_platform_critical_exit(critical);")
            lines.append("        return EFW_OK;")
        lines.extend(["    default: return EFW_ERR_RANGE;", "    }", "}", ""])
        return lines

    # ---- 槽位 -------------------------------------------------------------
    def _slot_symbol(self, slot: Mapping[str, object]) -> str:
        return f"efw_slot_{slot['owner']['node']}_{slot['owner']['port']}"

    def _slot_declarations(self) -> list[str]:
        lines: list[str] = []
        for slot_id in sorted(self.slots):
            slot = self.slots[slot_id]
            c_type = self._c_type(slot["value_type"])
            name = self._slot_symbol(slot)
            if slot["value_type"].startswith("record:"):
                lines.append(f"void {name}_set(const {c_type} *value);")
                lines.append(f"void {name}_get({c_type} *out);")
            else:
                lines.append(f"void {name}_set({c_type} value);")
                lines.append(f"{c_type} {name}_get(void);")
        return lines

    def _slots_header(self) -> str:
        body = "\n".join(self._slot_declarations())
        includes = "\n".join(f'#include "{header}"' for header in self._record_headers())
        return (
            f"/* 由 {GENERATOR} 生成，请勿手改。input_fingerprint={self.input_fingerprint} */\n"
            "#ifndef EFW_GENERATED_SLOTS_H\n"
            "#define EFW_GENERATED_SLOTS_H\n\n"
            "#include <stdbool.h>\n"
            "#include <stdint.h>\n"
            + (f"\n{includes}\n" if includes else "")
            + "\n#ifdef __cplusplus\nextern \"C\" {\n#endif\n\n"
            f"{body}\n\n"
            "#ifdef __cplusplus\n}\n#endif\n\n"
            "#endif /* EFW_GENERATED_SLOTS_H */\n"
        )

    def _slots_source(self) -> str:
        lines = [
            f"/* 由 {GENERATOR} 生成，请勿手改。input_fingerprint={self.input_fingerprint} */",
            '#include "efw_slots.h"',
            "",
        ]
        for slot_id in sorted(self.slots):
            slot = self.slots[slot_id]
            c_type = self._c_type(slot["value_type"])
            name = self._slot_symbol(slot)
            if slot["value_type"].startswith("record:"):
                lines.append(f"static {c_type} {name};")
            else:
                initial = self._literal(slot.get("initial"), slot["value_type"])
                lines.append(f"static {c_type} {name} = {initial};")
        lines.extend(["", ""])
        for slot_id in sorted(self.slots):
            slot = self.slots[slot_id]
            c_type = self._c_type(slot["value_type"])
            name = self._slot_symbol(slot)
            if slot["value_type"].startswith("record:"):
                lines.append(f"void {name}_set(const {c_type} *value)\n{{\n    {name} = *value;\n}}\n")
                lines.append(f"void {name}_get({c_type} *out)\n{{\n    *out = {name};\n}}\n")
            else:
                lines.append(f"void {name}_set({c_type} value)\n{{\n    {name} = value;\n}}\n")
                lines.append(f"{c_type} {name}_get(void)\n{{\n    return {name};\n}}\n")
        return "\n".join(lines).rstrip("\n") + "\n"

    def _literal(self, value: object, value_type: str) -> str:
        if value is None:
            return "false" if value_type == "bool" else "0"
        if value_type == "bool":
            return "true" if value else "false"
        if value_type == "f32":
            return f"{float(value)!r}f"
        return str(int(value))

    # ---- 应用 -------------------------------------------------------------
    def _app_header(self) -> str:
        lines = [
            f"/* 由 {GENERATOR} 生成，请勿手改。input_fingerprint={self.input_fingerprint} */",
            "#ifndef EFW_GENERATED_H",
            "#define EFW_GENERATED_H",
            "",
            '#include "efw/app/runtime.h"',
            '#include "efw/core/task.h"',
            '#include "efw_slots.h"',
            "",
            "#ifdef __cplusplus",
            'extern "C" {',
            "#endif",
            "",
            "efw_status_t efw_generated_prepare(efw_app_step_fn_t platform_init);",
            "efw_status_t efw_generated_configure(void);",
            "efw_status_t efw_generated_start(void);",
            "efw_status_t efw_generated_step(void);",
            "efw_status_t efw_generated_shutdown(void);",
            "const char *efw_generated_input_fingerprint(void);",
        ]
        if self.machines:
            lines.append("uint16_t efw_generated_state_current(uint16_t machine_index);")
            lines.append("efw_status_t efw_generated_state_post(uint16_t machine_index, uint16_t event_index);")
            lines.append("")
            for machine in self.machines:
                region = machine["region"]
                prefix = f"EFW_GENERATED_{machine['module']}_{machine['name']}".upper()
                lines.append(f"#define {prefix}_MACHINE {machine['index']}u")
                for index, state in enumerate(region["states"]):
                    lines.append(f"#define {prefix}_STATE_{state.upper()} {index}u")
                for index, event in enumerate(region["events"]):
                    lines.append(f"#define {prefix}_EVENT_{event.upper()} {index}u")
        lines.extend(
            [
                "",
                "#ifdef __cplusplus",
                "}",
                "#endif",
                "",
                "#endif /* EFW_GENERATED_H */",
                "",
            ]
        )
        return "\n".join(lines)

    def _hook_headers(self) -> list[str]:
        headers = {
            str(topic["hooks"]["context"]["header"])
            for topic in self.graph_topics.values()
            if isinstance(topic.get("hooks"), Mapping)
            and isinstance(topic["hooks"].get("context"), Mapping)
            and isinstance(topic["hooks"]["context"].get("header"), str)
        }
        return sorted(headers)

    def _app_source(self) -> str:
        lines = [
            f"/* 由 {GENERATOR} 生成，请勿手改。input_fingerprint={self.input_fingerprint} */",
            '#include "efw_generated.h"',
            "",
            '#include "efw/core/channel.h"',
            '#include "efw/core/lifecycle.h"',
            '#include "efw/core/mailbox.h"',
            '#include "efw/platform/platform.h"',
            "",
        ]
        hook_headers = self._hook_headers()
        includes = list(dict.fromkeys([*hook_headers, *self._context_headers(), *self._algorithm_headers()]))
        for header in includes:
            lines.append(f'#include "{header}"')
        if includes:
            lines.append("")
        contexts = self._context_declarations()
        if contexts:
            lines.extend(contexts + [""])
        algorithms = self._algorithm_declarations()
        if algorithms:
            lines.extend(algorithms + [""])
        channels = self._channel_declarations()
        if channels:
            lines.extend(channels + [""])
        states = self._state_declarations()
        if states:
            lines.extend(states)
        hooks = self._hook_prototypes()
        if hooks:
            lines.extend(hooks + [""])
        for machine in self.machines:
            lines.extend(self._state_step_source(machine))
        prototypes = self._prototypes()
        if prototypes:
            lines.extend(prototypes + [""])
        functions = self._functions()
        for task, name in functions:
            lines.extend(self._task_source(task, name))
        lines.extend(self._descriptors(functions))
        lines.extend(self._state_services())
        lines.extend(self._lifecycle(functions))
        return "\n".join(lines).rstrip("\n") + "\n"

    def _functions(self) -> list[tuple[Mapping[str, object], str]]:
        functions: list[tuple[Mapping[str, object], str]] = []
        for task in self.plan["tasks"]:
            functions.append((task, f"efw_task_{task['module']}_{task['id'].split('/')[2]}"))
        for entry in self.plan["initialization"]["modules"]:
            init = entry["task_init"]
            if init is not None:
                functions.append((init, f"efw_init_{entry['module']}_{init['id'].split('/')[2]}"))
        return functions

    def _prototypes(self) -> list[str]:
        lines: list[str] = []
        seen: set[str] = set()
        for (node_id, phase), entry in sorted(self.bindings.items()):
            if entry["binding"]["function"] in seen:
                continue
            seen.add(entry["binding"]["function"])
            signature = entry["signature"]
            params = ", ".join(signature["params"]) or "void"
            lines.append(f"extern {signature['return_type']} {entry['binding']['function']}({params});")
        return lines

    def _task_source(self, task: Mapping[str, object], name: str) -> list[str]:
        lines = [f"static efw_status_t {name}(void *ctx)", "{", "    EFW_UNUSED(ctx);"]
        if str(task["id"]).startswith("task/"):
            for machine in self.module_machines.get(str(task["module"]), []):
                lines.append(f"    {self._state_step(machine)}();")
        for slot in self._dirty_slots(task):
            lines.append(f"    int dirty_{self._slot_symbol(slot)} = 0;")
        for slot_id in task["previous_captures"]:
            if slot_id not in self.slots:
                continue
            slot = self.slots[slot_id]
            c_type = self._c_type(slot["value_type"])
            symbol = self._slot_symbol(slot)
            if slot["value_type"].startswith("record:"):
                lines.append(f"    {c_type} cap_{symbol};")
                lines.append(f"    {symbol}_get(&cap_{symbol});")
            else:
                lines.append(f"    {c_type} cap_{symbol} = {symbol}_get();")
        entry = task["entry"]
        gate_tokens = {
            f"{step['gate']['source']['node']}_{step['gate']['source']['port']}"
            for step in task["steps"]
            if step["gate"]["kind"] == "event"
        }
        lines.append(f"    int tok_{entry['node']}_{entry['port']} = 1;")
        for token in sorted(gate_tokens - {f"{entry['node']}_{entry['port']}"}):
            lines.append(f"    int tok_{token} = 0;")
        for step in task["steps"]:
            lines.extend(self._step_source(step, gate_tokens, task))
        lines.extend(["    return EFW_OK;", "}", ""])
        return lines

    def _written_slots(self, task: Mapping[str, object]) -> list[dict]:
        slots: dict[str, dict] = {}
        for step in task["steps"]:
            node = self.nodes[step["node_id"]]
            for slot_id in step["outputs"]:
                if slot_id in self.slots:
                    slots[slot_id] = self.slots[slot_id]
            binding = self.bindings.get((step["node_id"], "run"))
            if binding is not None and binding["binding"]["returns"]["kind"] == "value":
                slot_id = self._output_slot(node, binding["binding"]["returns"].get("port"))
                if slot_id in self.slots:
                    slots[slot_id] = self.slots[slot_id]
        return [slots[key] for key in sorted(slots)]

    def _dirty_slots(self, task: Mapping[str, object]) -> list[dict]:
        """写出槽位与 current 读取槽位都需要本 release 的 dirty 位。"""
        slots = {slot["id"]: slot for slot in self._written_slots(task)}
        for step in task["steps"]:
            for item in step["inputs"]:
                if item["read"] != "current":
                    continue
                slot = self.slots.get(item["slot_id"])
                if slot is not None:
                    slots[slot["id"]] = slot
        return [slots[key] for key in sorted(slots)]

    def _step_source(
        self, step: Mapping[str, object], gate_tokens: set[str], task: Mapping[str, object]
    ) -> list[str]:
        if step["op"]["kind"] == "branch":
            return self._branch_source(step, gate_tokens)
        if step["op"]["kind"] == "publish":
            return self._publish_source(step, gate_tokens)
        if step["op"]["kind"] == "poll":
            return self._poll_source(step, gate_tokens)
        if step["op"]["kind"] == "algorithm":
            return self._algorithm_source(step, gate_tokens, task)
        provider = provider_for_node(self.nodes[step["node_id"]])
        if provider is None or provider.operation != "call":
            self.error(
                EFW0340,
                f"节点 {step['node_id']} 没有可用的 binding Provider",
                "使用已接入的 project_binding/project_c 组件执行方式",
                "provider-not-supported",
                node_id=step["node_id"],
            )
            return []
        node = self.nodes[step["node_id"]]
        binding = self.bindings.get((step["node_id"], "run"))
        if binding is None:
            self.error(
                EFW0210,
                f"节点 {step['node_id']} 缺少可用的 run 绑定",
                "补齐 bindings.run 并提供 verified 源码定义",
                "binding-not-resolved",
                node_id=step["node_id"],
            )
            return []
        if not self._check_signature(node, binding):
            return []
        condition = self._effective_gate(step)
        lines = [f"    if ({condition})", "    {"]
        local_names: dict[str, str] = {}
        for item in step["inputs"]:
            slot = self.slots.get(item["slot_id"])
            if slot is None:
                continue
            c_type = SCALAR_C[slot["value_type"]]
            local = f"in_{item['port']}"
            local_names[item["port"]] = local
            if item["read"] == "previous":
                lines.append(f"        {c_type} {local} = cap_{self._slot_symbol(slot)};")
            else:
                lines.append(f"        {c_type} {local} = {self._slot_symbol(slot)}_get();")
        call = self._call_expression(node, binding, local_names)
        returns = binding["binding"]["returns"]
        if returns["kind"] == "status":
            lines.extend(
                [
                    f"        efw_status_t status = {call};",
                    "        if (status != EFW_OK)",
                    "        {",
                    "            return status;",
                    "        }",
                ]
            )
        elif returns["kind"] == "value":
            output_port = returns.get("port")
            slot_id = self._output_slot(node, output_port)
            if slot_id is None or slot_id not in self.slots:
                self.error(
                    EFW0301,
                    f"节点 {step['node_id']} 的返回值端口 {output_port} 没有槽位",
                    "把 returns.port 指向已声明的 data 输出",
                    "return-slot-missing",
                    node_id=step["node_id"],
                )
                return []
            slot = self.slots[slot_id]
            symbol = self._slot_symbol(slot)
            lines.append(f"        {self._c_type(slot['value_type'])} value = {call};")
            if slot["value_type"].startswith("record:"):
                lines.append(f"        {symbol}_set(&value);")
            else:
                lines.append(f"        {symbol}_set(value);")
            lines.append(f"        dirty_{symbol} = 1;")
        else:
            lines.append(f"        {call};")
        success = step["success_event"]
        if success is not None:
            token = f"{success['node']}_{success['port']}"
            if token in gate_tokens:
                lines.append(f"        tok_{token} = 1;")
        lines.extend(["    }", ""])
        return lines

    def _algorithm_source(
        self, step: Mapping[str, object], gate_tokens: set[str], task: Mapping[str, object]
    ) -> list[str]:
        node = self.nodes[step["node_id"]]
        node_id = str(node["id"])
        implementation = step["op"].get("implementation") or node.get("implementation")
        spec = algorithm_implementation(node)
        if spec is None or spec.identifier != implementation:
            self.error(
                EFW0340,
                f"算法节点 {node_id} 的实现 {implementation or '缺失'} 尚未接入生成器",
                "在 efw_studio/compiler/algorithms.py 接入 EFW 核心算法 ABI",
                "algorithm-implementation-unsupported",
                node_id=node_id,
            )
            return []
        renderer = spec.renderer
        inputs = {port["name"]: port for port in node["inputs"]}
        outputs = {port["name"]: port for port in node["outputs"]}
        valid = True
        for name, value_type in spec.inputs:
            port = inputs.get(name)
            if port is None or port.get("channel") != "data" or port.get("value_type") != value_type:
                self.error(
                    EFW0340,
                    f"算法节点 {node_id} 缺少 {name}:{value_type} 输入端口",
                    "让组件描述符与 EFW 算法 ABI 保持一致",
                    "algorithm-port-mismatch",
                    node_id=node_id,
                )
                valid = False
        for name, value_type in spec.outputs:
            port = outputs.get(name)
            if port is None or port.get("channel") != "data" or port.get("value_type") != value_type:
                self.error(
                    EFW0340,
                    f"算法节点 {node_id} 缺少 {name}:{value_type} 输出端口",
                    "让组件描述符与 EFW 算法 ABI 保持一致",
                    "algorithm-port-mismatch",
                    node_id=node_id,
                )
                valid = False
        if not valid:
            return []
        lines = [f"    if ({self._effective_gate(step)})", "    {"]
        input_lines, names = self._input_lines(step)
        lines.extend(input_lines)
        if renderer == "pid":
            setpoint = names.get("setpoint")
            feedback = names.get("feedback")
            if setpoint is None or feedback is None:
                self.error(
                    EFW0303,
                    f"算法节点 {node_id} 的 setpoint/feedback 输入未连接",
                    "为 PID 的设定值与反馈值接入 current 数据",
                    "algorithm-input-missing",
                    node_id=node_id,
                )
                return []
            config = task.get("config")
            period = config.get("period_ms") if isinstance(config, Mapping) else None
            if isinstance(period, bool) or not isinstance(period, int) or period <= 0:
                self.error(
                    EFW0340,
                    f"算法节点 {node_id} 所在任务没有有效周期",
                    "把 PID 放到带 period_ms 的 task.tick 执行链",
                    "algorithm-period-missing",
                    node_id=node_id,
                )
                return []
            feedforward = names.get("feedforward", "0.0f")
            lines.extend(
                [
                    f"        efw_pid_input_t in_pid = {{ .setpoint = {setpoint}, .feedback = {feedback}, "
                    f".dt = {self._float_literal(period / 1000.0)}, .feedforward = {feedforward} }};",
                    "        efw_pid_output_t out_pid = {0};",
                    f"        efw_status_t status = efw_pid_run(&efw_algo_{node_id}, &in_pid, "
                    "(uint16_t)sizeof(in_pid), &out_pid, (uint16_t)sizeof(out_pid));",
                    "        if (status != EFW_OK) { return status; }",
                ]
            )
            slot_id = self._output_slot(node, "output")
            if slot_id is None or slot_id not in self.slots:
                self.error(
                    EFW0301,
                    f"算法节点 {node_id} 的 output 没有槽位",
                    "保留 PID 控制输出端口",
                    "algorithm-slot-missing",
                    node_id=node_id,
                )
                return []
            symbol = self._slot_symbol(self.slots[slot_id])
            lines.append(f"        {symbol}_set(out_pid.output);")
            lines.append(f"        dirty_{symbol} = 1;")
        elif renderer == "moving_average":
            value = names.get("in")
            if value is None:
                self.error(
                    EFW0303,
                    f"算法节点 {node_id} 的 in 输入未连接",
                    "为滑动平均接入 current 数据",
                    "algorithm-input-missing",
                    node_id=node_id,
                )
                return []
            lines.extend(
                [
                    "        float filtered = 0.0f;",
                    f"        efw_status_t status = efw_moving_avg_run(&efw_algo_{node_id}, &{value}, "
                    f"(uint16_t)sizeof({value}), &filtered, (uint16_t)sizeof(filtered));",
                    "        if (status != EFW_OK) { return status; }",
                ]
            )
            slot_id = self._output_slot(node, "out")
            if slot_id is None or slot_id not in self.slots:
                self.error(
                    EFW0301,
                    f"算法节点 {node_id} 的 out 没有槽位",
                    "保留滑动平均滤波输出端口",
                    "algorithm-slot-missing",
                    node_id=node_id,
                )
                return []
            symbol = self._slot_symbol(self.slots[slot_id])
            lines.append(f"        {symbol}_set(filtered);")
            lines.append(f"        dirty_{symbol} = 1;")
        success = step["success_event"]
        if success is not None:
            token = f"{success['node']}_{success['port']}"
            if token in gate_tokens:
                lines.append(f"        tok_{token} = 1;")
        lines.extend(["    }", ""])
        return lines

    def _input_lines(
        self, step: Mapping[str, object], only_port: str | None = None
    ) -> tuple[list[str], dict[str, str]]:
        lines: list[str] = []
        names: dict[str, str] = {}
        for item in step["inputs"]:
            if only_port is not None and item["port"] != only_port:
                continue
            slot = self.slots.get(item["slot_id"])
            if slot is None:
                continue
            c_type = self._c_type(slot["value_type"])
            local = f"in_{item['port']}"
            names[item["port"]] = local
            if slot["value_type"].startswith("record:"):
                if item["read"] == "previous":
                    lines.append(f"        {c_type} {local} = cap_{self._slot_symbol(slot)};")
                else:
                    lines.append(f"        {c_type} {local};")
                    lines.append(f"        {self._slot_symbol(slot)}_get(&{local});")
            elif item["read"] == "previous":
                lines.append(f"        {c_type} {local} = cap_{self._slot_symbol(slot)};")
            else:
                lines.append(f"        {c_type} {local} = {self._slot_symbol(slot)}_get();")
        return lines, names

    def _publish_source(self, step: Mapping[str, object], gate_tokens: set[str]) -> list[str]:
        topic = self.topics.get(step["op"]["topic_id"])
        if topic is None:
            self.error(
                EFW0340,
                f"节点 {step['node_id']} 的 publish 话题不存在",
                "检查 topic_ref 与根图路由",
                "topic-not-found",
                node_id=step["node_id"],
            )
            return []
        symbol = self._topic_symbol(topic)
        hooks = self._topic_hooks(topic)
        lines = [f"    if ({self._effective_gate(step)})", "    {"]
        if topic["payload_type"] == "void":
            lines.append("        uint8_t marker = 1u;")
            data, size = "&marker", "1u"
        elif topic["payload_type"].startswith("record:") and hooks and hooks.get("publish"):
            c_type = self._c_type(topic["payload_type"])
            call = self._hook_call(hooks, "publish", "&payload")
            if call is None:
                self.error(
                    EFW0340,
                    f"话题 {topic['id']} 的 publish hook 不完整",
                    "补齐 hooks.publish 与 hooks.context",
                    "hook-incomplete",
                    node_id=step["node_id"],
                )
                return []
            lines.append(f"        {c_type} payload = {{0}};")
            lines.append(f"        {call};")
            data, size = "&payload", "sizeof(payload)"
        else:
            inputs, _ = self._input_lines(step, "payload")
            lines.extend(inputs)
            data, size = "&in_payload", "sizeof(in_payload)"
        if topic["mode"] == "latest":
            lines.append(
                f"        efw_status_t status = efw_mailbox_publish_owned(&{symbol}, &{symbol}, "
                f"{data}, (uint16_t)({size}), 0u);"
            )
            lines.append("        if (status != EFW_OK) { return status; }")
        else:
            lines.append(
                f"        efw_status_t status = efw_spsc_channel_push_owned(&{symbol}, &{symbol}, "
                f"{data}, (uint32_t)({size}));"
            )
            if topic["overflow"] == "drop_newest":
                lines.append("        if (status != EFW_OK && status != EFW_ERR_FULL) { return status; }")
            else:
                lines.append("        if (status != EFW_OK) { return status; }")
        success = step["success_event"]
        if success is not None:
            token = f"{success['node']}_{success['port']}"
            if token in gate_tokens:
                lines.append(f"        tok_{token} = 1;")
        lines.extend(["    }", ""])
        return lines

    def _poll_source(self, step: Mapping[str, object], gate_tokens: set[str]) -> list[str]:
        topic = self.topics.get(step["op"]["topic_id"])
        inbox = self.inboxes.get(step["op"]["inbox_id"])
        if topic is None or inbox is None:
            self.error(
                EFW0340,
                f"节点 {step['node_id']} 的 poll 话题或 inbox 不存在",
                "检查 topic_ref、订阅节点归属与根图路由",
                "topic-not-found",
                node_id=step["node_id"],
            )
            return []
        symbol = self._topic_symbol(topic)
        hooks = self._topic_hooks(topic)
        lines = [f"    if ({self._effective_gate(step)})", "    {"]
        if topic["payload_type"] == "void":
            lines.append("        uint8_t marker = 0u;")
            value, size = "&marker", "1u"
            slot = None
        else:
            node = self.nodes[step["node_id"]]
            slot_id = self._output_slot(node, "payload")
            slot = self.slots.get(slot_id) if slot_id else None
            if slot is None:
                self.error(
                    EFW0301,
                    f"订阅节点 {step['node_id']} 的 payload 没有槽位",
                    "在模型里保留订阅 payload 输出",
                    "poll-slot-missing",
                    node_id=step["node_id"],
                )
                return []
            c_type = self._c_type(slot["value_type"])
            if slot["value_type"].startswith("record:"):
                lines.append(f"        {c_type} value = {{0}};")
            else:
                lines.append(f"        {c_type} value = 0;")
            value, size = "&value", "sizeof(value)"
        if topic["mode"] == "latest":
            read = (
                f"efw_mailbox_read_new_owned(&{symbol}, &efw_reader_{inbox['subscriber_id']}, "
                f"&efw_reader_{inbox['subscriber_id']}, {value}, (uint16_t)({size}), NULL)"
            )
        else:
            read = f"efw_spsc_channel_pop_owned(&{symbol}, &{symbol}, {value}, (uint32_t)({size}))"
        lines.append(f"        efw_status_t status = {read};")
        lines.append("        if (status == EFW_OK)")
        lines.append("        {")
        if slot is not None:
            if slot["value_type"].startswith("record:") and hooks and hooks.get("subscribe"):
                call = self._hook_call(hooks, "subscribe", "&value")
                if call is None:
                    self.error(
                        EFW0340,
                        f"话题 {topic['id']} 的 subscribe hook 不完整",
                        "补齐 hooks.subscribe 与 hooks.context",
                        "hook-incomplete",
                        node_id=step["node_id"],
                    )
                    return []
                lines.append(f"            {call};")
            slot_symbol = self._slot_symbol(slot)
            if slot["value_type"].startswith("record:"):
                lines.append(f"            {slot_symbol}_set(&value);")
            else:
                lines.append(f"            {slot_symbol}_set(value);")
            lines.append(f"            dirty_{slot_symbol} = 1;")
        success = step["success_event"]
        if success is not None:
            token = f"{success['node']}_{success['port']}"
            if token in gate_tokens:
                lines.append(f"            tok_{token} = 1;")
        lines.append("        }")
        lines.append("        else if (status != EFW_ERR_NOT_FOUND && status != EFW_ERR_NOT_READY)")
        lines.append("        {")
        lines.append("            return status;")
        lines.append("        }")
        lines.extend(["    }", ""])
        return lines

    def _check_signature(self, node: Mapping[str, object], binding: Mapping[str, object]) -> bool:
        params = binding["signature"]["params"]
        args = binding["binding"]["args"]
        if len(args) != len(params):
            self.error(
                EFW0301,
                f"节点 {node['id']} 的参数数量与函数签名不一致",
                "让每个 C 参数都有显式来源，且不重复映射",
                "signature-arity",
                node_id=node["id"],
            )
            return False
        inputs = {port["name"]: port for port in node["inputs"]}
        for item in args:
            index = item["param"]
            if not isinstance(index, int) or not 0 <= index < len(params):
                self.error(
                    EFW0301,
                    f"节点 {node['id']} 的参数索引 {index} 越界",
                    "按函数参数下标映射",
                    "signature-index",
                    node_id=node["id"],
                )
                return False
            source = item["source"]
            if source.get("kind") == "context":
                context = self.contexts.get(node["id"])
                expected = (
                    _normalize_c_type(f"{context['c_type']} *") if context is not None else None
                )
                if expected is None or _normalize_c_type(params[index]) != expected:
                    self.error(
                        EFW0301,
                        f"节点 {node['id']} 的参数 {index} 与 context 类型不匹配",
                        "context.c_type 必须与 C 形参的指针类型一致",
                        "context-signature",
                        node_id=node["id"],
                    )
                    return False
                continue
            if source.get("kind") not in ("port", "output"):
                continue
            if source.get("kind") == "port":
                port = inputs.get(source.get("name"))
            else:
                port = next(
                    (candidate for candidate in node["outputs"] if candidate.get("name") == source.get("port")),
                    None,
                )
            expected = SCALAR_C.get(port["value_type"]) if port else None
            if expected is None or _normalize_c_type(params[index]) != expected:
                self.error(
                    EFW0301,
                    f"节点 {node['id']} 的参数 {index} 类型不匹配",
                    "端口类型必须与 C 形参完全一致，禁止隐式转换",
                    "signature-type",
                    node_id=node["id"],
                )
                return False
            continue
        return True

    def _gate_condition(self, gate: Mapping[str, object]) -> str:
        if gate["kind"] == "event":
            return f"tok_{gate['source']['node']}_{gate['source']['port']}"
        conditions = []
        for slot_id in gate["slot_ids"]:
            slot = self.slots.get(slot_id)
            if slot is not None:
                conditions.append(f"dirty_{self._slot_symbol(slot)}")
        return " || ".join(conditions) or "0"

    def _effective_gate(self, step: Mapping[str, object]) -> str:
        """gate 之外，所有 current 输入还必须在本次 release 更新（§7.1 规则 4）。"""
        conditions = [self._gate_condition(step["gate"])]
        for item in step["inputs"]:
            if item["read"] != "current":
                continue
            slot = self.slots.get(item["slot_id"])
            if slot is not None:
                conditions.append(f"dirty_{self._slot_symbol(slot)}")
        seen: set[str] = set()
        unique = [item for item in conditions if not (item in seen or seen.add(item))]
        return " && ".join(unique)

    def _branch_source(self, step: Mapping[str, object], gate_tokens: set[str]) -> list[str]:
        condition = self._effective_gate(step)
        lines = [f"    if ({condition})", "    {"]
        local: str | None = None
        for item in step["inputs"]:
            if item["port"] != step["op"]["condition_port"]:
                continue
            slot = self.slots.get(item["slot_id"])
            if slot is None:
                continue
            c_type = SCALAR_C[slot["value_type"]]
            local = f"in_{item['port']}"
            if item["read"] == "previous":
                lines.append(f"        {c_type} {local} = cap_{self._slot_symbol(slot)};")
            else:
                lines.append(f"        {c_type} {local} = {self._slot_symbol(slot)}_get();")
        if local is None:
            self.error(
                EFW0303,
                f"分支 {step['node_id']} 缺少 condition 输入",
                "把 bool 数据输出连接到 condition 端口",
                "branch-condition-missing",
                node_id=step["node_id"],
            )
            return []
        true_token = f"{step['op']['on_true']['node']}_{step['op']['on_true']['port']}"
        false_token = f"{step['op']['on_false']['node']}_{step['op']['on_false']['port']}"
        lines.extend([f"        if ({local})", "        {"])
        if true_token in gate_tokens:
            lines.append(f"            tok_{true_token} = 1;")
        lines.append("        }")
        lines.append("        else")
        lines.append("        {")
        if false_token in gate_tokens:
            lines.append(f"            tok_{false_token} = 1;")
        lines.append("        }")
        lines.extend(["    }", ""])
        return lines

    def _call_expression(
        self, node: Mapping[str, object], binding: Mapping[str, object], local_names: Mapping[str, str]
    ) -> str:
        args = ", ".join(
            self._argument(node, item, local_names) for item in sorted(binding["binding"]["args"], key=lambda entry: entry["param"])
        )
        return f"{binding['binding']['function']}({args})"

    def _argument(
        self, node: Mapping[str, object], item: Mapping[str, object], local_names: Mapping[str, str]
    ) -> str:
        source = item["source"]
        if source["kind"] == "context":
            if node["id"] not in self.contexts:
                self.error(
                    EFW0340,
                    f"节点 {node['id']} 的绑定引用了未声明的 context",
                    "在实例上声明 context.c_type/header",
                    "context-missing",
                    node_id=node["id"],
                )
                return "0"
            return f"&efw_context_{node['id']}"
        if source["kind"] == "port":
            return local_names.get(source["name"], "0")
        if source["kind"] == "prop":
            return _prop_literal(node.get("props", {}).get(source["name"]))
        if source["kind"] == "output":
            slot_id = self._output_slot(node, source.get("port"))
            slot = self.slots.get(slot_id) if slot_id is not None else None
            if slot is None or self._c_type(slot.get("value_type")) is None:
                self.error(
                    EFW0301,
                    f"节点 {node['id']} 的 output 参数来源无可用标量槽位",
                    "output 参数来源必须指向当前节点可读的 data 输出",
                    "output-arg-slot-invalid",
                    node_id=node["id"],
                )
                return "0"
            return f"{self._slot_symbol(slot)}_get()"
        self.error(
            EFW0340,
            f"节点 {node['id']} 的参数来源 {source['kind']} 在 M2 尚未实现",
            "M2 只生成 port/prop 参数；context 随后续阶段接入",
            "argument-source-unsupported",
            node_id=node["id"],
        )
        return "0"

    def _output_slot(self, node: Mapping[str, object], port_name: object) -> str | None:
        for port in node["outputs"]:
            if port["name"] == port_name:
                return port.get("slot_id")
        return None

    def _descriptors(self, tasks: list[tuple[Mapping[str, object], str]]) -> list[str]:
        lines: list[str] = []
        for task, name in tasks:
            config = task.get("config")
            if config is None:
                continue
            task_name = task["id"].replace("init/", "init::")
            lines.extend(
                [
                    f"static const efw_task_descriptor_t g_desc_{name} = {{",
                    f'    "{task_name}",',
                    f"    {name},",
                    "    NULL,",
                    "    {"
                    f"{config['period_ms']}u, {config['deadline_ms']}u, {config['budget_us']}u, "
                    f"{CRITICALITY[config['criticality']]}, {OVERRUN[config['overrun_policy']]}, "
                    f"{CALLBACK_FAILURE[config['callback_failure_policy']]}"
                    "},",
                    "};",
                    "",
                ]
            )
        return lines

    def _binding_call(self, node_id: str, phase: str) -> str | None:
        binding = self.bindings.get((node_id, phase))
        if binding is None:
            return None
        node = self.nodes[node_id]
        if not self._check_signature(node, binding):
            return None
        args: list[str] = []
        for item in sorted(binding["binding"]["args"], key=lambda entry: entry["param"]):
            source = item["source"]
            if source["kind"] == "prop":
                args.append(_prop_literal(node.get("props", {}).get(source["name"])))
            elif source["kind"] == "context":
                if node_id not in self.contexts:
                    self.error(
                        EFW0340,
                        f"节点 {node_id} 的 {phase} 绑定引用了未声明的 context",
                        "在实例上声明 context.c_type/header",
                        "context-missing",
                        node_id=node_id,
                    )
                    return None
                args.append(f"&efw_context_{node_id}")
            else:
                self.error(
                    EFW0211,
                    f"节点 {node_id} 的 {phase} 绑定依赖运行期数据",
                    "init/stop 只允许 context 或 prop 参数",
                    "lifecycle-data-arg",
                    node_id=node_id,
                )
                return None
        return f"{binding['binding']['function']}({', '.join(args)})"

    def _lifecycle_nodes(self) -> list[dict]:
        entries: list[dict] = []
        for module_entry in self.plan["initialization"]["modules"]:
            for node_id in module_entry["binding_order"]:
                init = self.bindings.get((node_id, "init"))
                stop = self.bindings.get((node_id, "stop"))
                if init is None and stop is None:
                    continue
                entries.append(
                    {
                        "module": module_entry["module"],
                        "node": node_id,
                        "init": init,
                        "stop": stop,
                    }
                )
        return entries

    def _unregister_lines(self, count: int) -> list[str]:
        lines: list[str] = []
        tasks = self.plan["task_order"]
        for index in range(min(count, len(tasks)) - 1, -1, -1):
            lines.append(f"    if (efw_task_registered_{index})")
            lines.append("    {")
            lines.append(f'        current = efw_app_remove_task(&efw_generated_app, "{tasks[index]}");')
            lines.append("        if (current == EFW_OK) efw_task_registered_" + str(index) + " = 0u;")
            lines.append("        if (current != EFW_OK && status == EFW_OK) status = current;")
            lines.append("    }")
        return lines

    def _lifecycle(self, functions: list[tuple[Mapping[str, object], str]]) -> list[str]:
        prepare = self._channel_prepare()
        lifecycle = self._lifecycle_nodes()
        tasks = self.plan["task_order"]
        lines: list[str] = []
        for entry in lifecycle:
            lines.append(f"static uint8_t efw_lifecycle_{entry['node']};")
        for index in range(len(tasks)):
            lines.append(f"static uint8_t efw_task_registered_{index};")
        lines.extend(
            [
                "static efw_app_t efw_generated_app;",
                "static uint8_t efw_configure_done;",
                "static uint8_t efw_configure_failed;",
                "static uint8_t efw_shutdown_done;",
                "static efw_status_t efw_shutdown_status;",
                "",
            ]
        )

        lines.extend(["static efw_status_t efw_generated_channels_prepare(void)", "{"])
        if prepare:
            lines.append("    efw_status_t status;")
            lines.extend(prepare)
        lines.extend(["    return EFW_OK;", "}", ""])

        lines.extend(
            [
                "efw_status_t efw_generated_prepare(efw_app_step_fn_t platform_init)",
                "{",
                "    efw_status_t status;",
                "    if (!platform_init) return EFW_ERR_INVALID;",
                "    status = efw_app_prepare(&efw_generated_app, platform_init);",
                "    if (status != EFW_OK) return status;",
                "    efw_configure_done = 0u;",
                "    efw_configure_failed = 0u;",
                "    efw_shutdown_done = 0u;",
                "    efw_shutdown_status = EFW_OK;",
            ]
        )
        for index in range(len(tasks)):
            lines.append(f"    efw_task_registered_{index} = 0u;")
        lines.extend(self._algorithm_prepare())
        lines.extend(
            [
                "    status = efw_generated_channels_prepare();",
                "    if (status != EFW_OK)",
                "    {",
                "        (void)efw_app_stop(&efw_generated_app);",
                "        return status;",
                "    }",
                "    return EFW_OK;",
                "}",
                "",
            ]
        )

        stops = [entry for entry in lifecycle if entry["stop"] is not None]
        lines.extend(["static efw_status_t efw_generated_cleanup(void)", "{"])
        if stops:
            lines.append("    efw_status_t status = EFW_OK;")
            lines.append("    efw_status_t current;")
        for entry in reversed(lifecycle):
            lines.append(f"    if (efw_lifecycle_{entry['node']})")
            lines.append("    {")
            lines.append(f"        efw_lifecycle_{entry['node']} = 0u;")
            call = self._binding_call(entry["node"], "stop") if entry["stop"] is not None else None
            if call is not None:
                returns = entry["stop"]["binding"]["returns"]["kind"]
                if returns == "status":
                    lines.append(f"        current = {call};")
                    lines.append("        if (current != EFW_OK && status == EFW_OK) status = current;")
                else:
                    lines.append(f"        {call};")
            lines.append("    }")
        if stops:
            lines.append("    return status;")
        else:
            lines.append("    return EFW_OK;")
        lines.extend(["}", ""])

        lines.extend(["efw_status_t efw_generated_configure(void)", "{"])
        if lifecycle or tasks:
            lines.append("    efw_status_t status;")
        if tasks:
            lines.append("    efw_status_t current;")
        lines.append("    if (efw_configure_done) return EFW_ERR_ALREADY_EXISTS;")
        lines.append("    if (efw_configure_failed) return EFW_ERR_INVALID_STATE;")
        for module_entry in self.plan["initialization"]["modules"]:
            for node_id in module_entry["binding_order"]:
                entry = next((item for item in lifecycle if item["node"] == node_id), None)
                if entry is None or entry["init"] is None:
                    continue
                call = self._binding_call(node_id, "init")
                if call is None:
                    lines.append("    efw_generated_cleanup();")
                    lines.append("    efw_configure_failed = 1u;")
                    lines.append("    return EFW_ERR_INVALID;")
                    break
                returns = entry["init"]["binding"]["returns"]["kind"]
                if returns == "status":
                    lines.append(f"    status = {call};")
                    lines.append("    if (status != EFW_OK)")
                    lines.append("    {")
                    lines.append("        efw_generated_cleanup();")
                    lines.append("        efw_configure_failed = 1u;")
                    lines.append("        return status;")
                    lines.append("    }")
                else:
                    lines.append(f"    {call};")
                lines.append(f"    efw_lifecycle_{node_id} = 1u;")
            for node_id in module_entry["binding_order"]:
                entry = next((item for item in lifecycle if item["node"] == node_id), None)
                if entry is not None and entry["init"] is None:
                    lines.append(f"    efw_lifecycle_{node_id} = 1u;")
            init = module_entry.get("task_init")
            if init is not None:
                root = init["id"].split("/")[2]
                lines.append(f"    status = efw_init_{module_entry['module']}_{root}(NULL);")
                lines.append("    if (status != EFW_OK)")
                lines.append("    {")
                lines.append("        efw_generated_cleanup();")
                lines.append("        efw_configure_failed = 1u;")
                lines.append("        return status;")
                lines.append("    }")
        for index, task_id in enumerate(tasks):
            root = task_id.split("/")[2]
            module = task_id.split("/")[1]
            lines.append(
                f"    status = efw_app_add_task(&efw_generated_app, &g_desc_efw_task_{module}_{root});"
            )
            lines.append("    if (status != EFW_OK)")
            lines.append("    {")
            if index:
                lines.extend(self._unregister_lines(index))
            lines.append("        efw_generated_cleanup();")
            lines.append("        efw_configure_failed = 1u;")
            lines.append("        return status;")
            lines.append("    }")
            lines.append(f"    efw_task_registered_{index} = 1u;")
        lines.append("    efw_configure_done = 1u;")
        lines.extend(["    return EFW_OK;", "}", ""])

        lines.extend(
            [
                "efw_status_t efw_generated_start(void)",
                "{",
                "    if (efw_lifecycle_get_state() == EFW_LIFECYCLE_RUNNING) return EFW_OK;",
                "    if (!efw_configure_done || efw_configure_failed) return EFW_ERR_INVALID_STATE;",
                "    if (efw_lifecycle_get_state() != EFW_LIFECYCLE_CONFIGURING) return EFW_ERR_INVALID_STATE;",
                "    return efw_app_start(&efw_generated_app);",
                "}",
                "",
                "efw_status_t efw_generated_step(void)",
                "{",
                "    return efw_app_step(&efw_generated_app);",
                "}",
                "",
            ]
        )

        lines.extend(["efw_status_t efw_generated_shutdown(void)", "{"])
        lines.append("    efw_status_t status = EFW_OK;")
        lines.append("    efw_status_t cleanup_status;")
        lines.append("    efw_status_t app_status;")
        if tasks:
            lines.append("    efw_status_t current;")
        lines.append("    if (efw_shutdown_done) return efw_shutdown_status;")
        lines.append(
            "    if (efw_lifecycle_get_state() != EFW_LIFECYCLE_CONFIGURING &&"
            " efw_lifecycle_get_state() != EFW_LIFECYCLE_MAINTENANCE &&"
            " efw_lifecycle_get_state() != EFW_LIFECYCLE_SAFE_STOP)"
        )
        lines.append("    {")
        lines.append("        return EFW_ERR_INVALID_STATE;")
        lines.append("    }")
        if tasks:
            lines.extend(self._unregister_lines(len(tasks)))
            lines.append("    if (status != EFW_OK) return status;")
        lines.append("    cleanup_status = efw_generated_cleanup();")
        lines.append("    if (status == EFW_OK) status = cleanup_status;")
        lines.append("    app_status = efw_app_stop(&efw_generated_app);")
        lines.append("    if (status == EFW_OK) status = app_status;")
        lines.append("    if (app_status != EFW_OK) return status;")
        lines.append("    efw_shutdown_done = 1u;")
        lines.append("    efw_shutdown_status = status;")
        lines.append("    return status;")
        lines.extend(["}", ""])
        lines.extend(
            [
                "const char *efw_generated_input_fingerprint(void)",
                "{",
                f'    return "{self.input_fingerprint}";',
                "}",
            ]
        )
        return lines

    # ---- JSON -------------------------------------------------------------
    def _json_artifact(self, name: str, value: object) -> Artifact:
        text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        return Artifact(name=name, content=text, sha256=sha256_hex(text.encode("utf-8")))


def _target_build_artifacts(
    inputs: BuildInputs,
) -> tuple[tuple[Artifact, ...], tuple[Diagnostic, ...]]:
    """Ask the resolved target backend for its build entry files.

    The compiler does not know which backends produce CMake, Keil, or any other
    build entry; it only aggregates what the registered backend provides.
    """
    from efw_studio.platform import backend_registry

    backend = backend_registry().for_kind_backend(inputs.platform_kind, inputs.backend)
    generator = getattr(backend.build, "generated_artifacts", None) if backend is not None else None
    if generator is None:
        return (), ()
    artifacts, diagnostics = generator(inputs)
    return tuple(artifacts), tuple(diagnostics)


def generate_artifacts(
    graph: ResolvedGraph,
    plan: Mapping[str, object],
    input_fingerprint: str,
    *,
    build_inputs: BuildInputs | None = None,
) -> tuple[tuple[Artifact, ...], tuple[Diagnostic, ...]]:
    """返回 (artifacts, diagnostics)；有 error 时 artifacts 为空。"""
    codegen = _Codegen(graph, plan, input_fingerprint)
    artifacts = codegen.generate()
    diagnostics = list(codegen.diagnostics)
    if not diagnostics and build_inputs is not None:
        extra, extra_diagnostics = _target_build_artifacts(build_inputs)
        diagnostics.extend(extra_diagnostics)
        if not extra_diagnostics:
            artifacts = (*artifacts, *extra)
    return artifacts if not diagnostics else (), tuple(sort_diagnostics(diagnostics))
