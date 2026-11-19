"""Host C 代码生成：只消费已验证的 ResolvedGraph 与 ExecutionPlan（§11、§17.3）。

边界：
- 不读模型、不重排执行顺序、不生成第二套 config；所有时序来自 plan。
- 有 error 时不返回任何产物；产物内容只依赖 graph/plan/指纹，字节级可复现。
- 槽位与 topic 载荷支持标量与 `types[]` 声明的 record；绑定参数支持每实例静态 context。
"""
from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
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
        includes = list(dict.fromkeys([*hook_headers, *self._context_headers()]))
        for header in includes:
            lines.append(f'#include "{header}"')
        if includes:
            lines.append("")
        contexts = self._context_declarations()
        if contexts:
            lines.extend(contexts + [""])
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
            lines.extend(self._step_source(step, gate_tokens))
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

    def _step_source(self, step: Mapping[str, object], gate_tokens: set[str]) -> list[str]:
        if step["op"]["kind"] == "branch":
            return self._branch_source(step, gate_tokens)
        if step["op"]["kind"] == "publish":
            return self._publish_source(step, gate_tokens)
        if step["op"]["kind"] == "poll":
            return self._poll_source(step, gate_tokens)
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
            if source.get("kind") != "port":
                continue
            port = inputs.get(source.get("name"))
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


def _safe_relative(value: str) -> bool:
    path = PurePosixPath(value)
    if not value or "\\" in value or path.is_absolute() or ".." in path.parts:
        return False
    # 这些字符会改变 CMake 参数/变量解析，不能只靠引号转义。
    return re.search(r'[";:$\r\n\x00]', value) is None


def _cmake_quote(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _host_main(tick_ms: int) -> str:
    return f"""#include <stdint.h>

#include "efw/core/lifecycle.h"
#include "efw/platform/host.h"
#include "efw_generated.h"

#ifndef EFW_HOST_TICKS
#define EFW_HOST_TICKS 100u
#endif
#ifndef EFW_HOST_TICK_MS
#define EFW_HOST_TICK_MS {tick_ms}u
#endif

int main(void)
{{
    if (efw_generated_prepare(efw_platform_host_init) != EFW_OK) return 1;
    if (efw_generated_configure() != EFW_OK) return 2;
    if (efw_generated_start() != EFW_OK) return 3;
    for (uint32_t i = 0u; i < EFW_HOST_TICKS; ++i) {{
        efw_platform_host_advance_time(EFW_HOST_TICK_MS, EFW_HOST_TICK_MS * 1000u);
        if (efw_generated_step() != EFW_OK) return 4;
    }}
    if (efw_lifecycle_transition(EFW_LIFECYCLE_MAINTENANCE) != EFW_OK) return 5;
    if (efw_generated_shutdown() != EFW_OK) return 6;
    return 0;
}}
"""


def _host_build_artifacts(
    inputs: BuildInputs,
) -> tuple[tuple[Artifact, ...], tuple[Diagnostic, ...]]:
    """为 host_cmake 生成 CMakeLists 与可选通用 main；不写任何绝对路径。"""
    if inputs.platform_kind != "host" or inputs.backend != "host_cmake":
        return (), ()
    diagnostics: list[Diagnostic] = []
    for value in (*inputs.user_sources, *inputs.include_roots):
        if not _safe_relative(value):
            diagnostics.append(
                Diagnostic(
                    code=EFW0340,
                    level="error",
                    phase="generate",
                    message=f"构建路径必须是项目内相对 POSIX 路径：{value!r}",
                    hint="移除绝对路径、反斜杠或 .. 段",
                    location=DiagnosticLocation(file=MODEL_FILE, json_pointer="/platform"),
                    subject="build:path",
                    reason="invalid-build-path",
                )
            )
    for name, value in inputs.defines:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            diagnostics.append(
                Diagnostic(
                    code=EFW0340,
                    level="error",
                    phase="generate",
                    message=f"构建宏名非法：{name!r}",
                    hint="宏名必须匹配 [A-Za-z_][A-Za-z0-9_]*",
                    location=DiagnosticLocation(file=MODEL_FILE, json_pointer="/build/defines"),
                    subject="build:define",
                    reason="invalid-build-define",
                )
            )
        elif re.search(r'[";$\r\n\x00]', value):
            diagnostics.append(
                Diagnostic(
                    code=EFW0340,
                    level="error",
                    phase="generate",
                    message=f"构建宏 {name!r} 的值包含非法字符",
                    hint='值不能包含引号、分号、$ 或换行',
                    location=DiagnosticLocation(file=MODEL_FILE, json_pointer="/build/defines"),
                    subject="build:define",
                    reason="invalid-build-define",
                )
            )
    if diagnostics:
        return (), tuple(sort_diagnostics(diagnostics))

    target = re.sub(r"[^A-Za-z0-9_]", "_", inputs.project_name)
    if not target or target[0].isdigit():
        target = f"efw_{target or 'app'}"
    project_root = "${CMAKE_CURRENT_SOURCE_DIR}/.."
    lines = [
        "cmake_minimum_required(VERSION 3.16)",
        f"project({target} LANGUAGES C)",
        "",
        'set(EFW_ROOT "" CACHE PATH "EFW runtime root")',
        "if(NOT EFW_ROOT)",
        "  foreach(candidate",
        '      "${CMAKE_CURRENT_SOURCE_DIR}/../efw"',
        '      "${CMAKE_CURRENT_SOURCE_DIR}/../../efw"',
        '      "$ENV{EFW_ROOT}")',
        '    if(EXISTS "${candidate}/include/efw/efw.h")',
        '      set(EFW_ROOT "${candidate}")',
        "      break()",
        "    endif()",
        "  endforeach()",
        "endif()",
        'if(NOT EXISTS "${EFW_ROOT}/include/efw/efw.h")',
        '  message(FATAL_ERROR "找不到 EFW_ROOT；请通过 -DEFW_ROOT=<path> 指定 efw 目录")',
        "endif()",
        "",
        f'set(PROJECT_ROOT "{project_root}")',
        f"add_executable({target}",
        '  "${CMAKE_CURRENT_SOURCE_DIR}/efw_app.c"',
        '  "${CMAKE_CURRENT_SOURCE_DIR}/efw_slots.c"',
    ]
    if not inputs.has_user_main:
        lines.append('  "${CMAKE_CURRENT_SOURCE_DIR}/efw_host_main.c"')
    lines.extend(
        [
            '  "${EFW_ROOT}/src/efw_all.c"',
            '  "${EFW_ROOT}/src/platform/host.c"',
            *[f'  "${{PROJECT_ROOT}}/{source}"' for source in inputs.user_sources],
            ")",
            f"target_include_directories({target} PRIVATE",
            '  "${CMAKE_CURRENT_SOURCE_DIR}"',
            '  "${PROJECT_ROOT}"',
            '  "${EFW_ROOT}/include"',
            '  "${EFW_ROOT}/src"',
            *[f'  "${{PROJECT_ROOT}}/{root}"' for root in inputs.include_roots],
            ")",
            f"target_compile_features({target} PRIVATE c_std_11)",
            f"target_compile_definitions({target} PRIVATE EFW_HOST_TICK_MS={inputs.tick_ms}u)",
        ]
    )
    if inputs.defines:
        defines = " ".join(
            f'{name}="{_cmake_quote(value)}"' for name, value in inputs.defines
        )
        lines.append(f"target_compile_definitions({target} PRIVATE {defines})")
    lines.extend(
        [
            f"target_link_libraries({target} PRIVATE m)",
            f'set_target_properties({target} PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${{CMAKE_BINARY_DIR}}/bin")',
            "",
        ]
    )
    artifacts: list[Artifact] = []
    if not inputs.has_user_main:
        artifacts.append(_artifact("generated/efw_host_main.c", _host_main(inputs.tick_ms)))
    artifacts.append(_artifact("generated/CMakeLists.txt", "\n".join(lines)))
    return tuple(artifacts), ()


def _artifact(name: str, content: str) -> Artifact:
    return Artifact(name=name, content=content, sha256=sha256_hex(content.encode("utf-8")))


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
        extra, extra_diagnostics = _host_build_artifacts(build_inputs)
        diagnostics.extend(extra_diagnostics)
        if not extra_diagnostics:
            artifacts = (*artifacts, *extra)
    return artifacts if not diagnostics else (), tuple(sort_diagnostics(diagnostics))
