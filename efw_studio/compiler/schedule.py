"""执行计划：由已验证的 ResolvedGraph 生成 ExecutionPlanView（§17.3、§23.4）。

边界：
- 只消费 graph 与已通过的连线；不回查原始模型、不读源码、不写盘、不生成 C。
- Kahn 拓扑按节点 ID 稳定决胜；没有完整计划时返回 None，调用方不得生成产物。
- M2 支持 adapter/preset 的 project_binding 与 project_c 调用、静态槽位；M3 起加入 logic.if guarded
  region；runtime provider 通过 execution_kind 进入调度，未实现的 provider 明确报 EFW0340。
"""
from __future__ import annotations

from typing import Mapping

from efw_studio.compiler.api import (
    EFW0303,
    EFW0320,
    EFW0322,
    EFW0340,
    Diagnostic,
    DiagnosticLocation,
    sort_diagnostics,
)
from efw_studio.compiler.resolve import DATA, EVENT, ResolvedGraph
from efw_studio.compiler.providers import provider_for_node

PLAN_VERSION = 1
MODEL_FILE = "efw.json"
STRUCTURAL_TYPES = frozenset({"module", "task.tick", "task.init"})
STATE_TYPES = frozenset({"state.state", "state.branch"})
SCALAR_BYTES = {"bool": 1, "i8": 1, "u8": 1, "i16": 2, "u16": 2, "i32": 4, "u32": 4, "f32": 4}


class _Planner:
    def __init__(self, graph: ResolvedGraph, input_fingerprint: str):
        self.graph = graph
        self.input_fingerprint = input_fingerprint
        self.diagnostics: list[Diagnostic] = []
        self.nodes: dict[str, dict] = {node["id"]: node for node in graph.nodes}
        self.topic_hooks: dict[str, dict] = {
            topic["id"]: topic.get("hooks")
            for topic in graph.topics
            if isinstance(topic.get("hooks"), dict)
        }
        self.incoming: dict[tuple[str, str], list[Mapping[str, object]]] = {}
        for link in graph.links:
            if link.get("kind") != "connection":
                continue
            target = link.get("to") or {}
            node_id = target.get("node")
            port = target.get("port")
            if isinstance(node_id, str) and isinstance(port, str):
                self.incoming.setdefault((node_id, port), []).append(link)

    # ---- 诊断 -------------------------------------------------------------
    def error(self, code: str, message: str, hint: str, reason: str, node_id: str | None = None) -> None:
        self.diagnostics.append(
            Diagnostic(
                code=code,
                level="error",
                phase="schedule",
                message=message,
                hint=hint,
                location=DiagnosticLocation(file=MODEL_FILE, node_id=node_id),
                subject=f"component:{node_id}" if node_id else "plan",
                reason=reason,
            )
        )

    # ---- 入口 -------------------------------------------------------------
    def build(self) -> dict | None:
        modules = self._module_order(
            [node["id"] for node in self.graph.nodes if node["type"] == "module"]
        )
        for node in self.graph.nodes:
            if node.get("parent") is None or node["type"] in STRUCTURAL_TYPES:
                continue
            if node["type"] in STATE_TYPES:
                continue
            if "task_id" not in node:
                self.error(
                    EFW0303,
                    f"可执行节点 {node['id']} 不属于任何 init/tick",
                    "把节点接到模块的执行链；孤立节点不能生成产物",
                    "unowned-node",
                    node_id=node["id"],
                )
        init_modules = []
        for module in modules:
            init_modules.append(
                {
                    "module": module,
                    "binding_order": self._binding_order(module),
                    "task_init": self._init_task(module),
                }
            )
        shutdown = [
            f"{item['module']}/{node}"
            for item in reversed(init_modules)
            for node in reversed(item["binding_order"])
        ]
        # 周期任务按模块依赖顺序注册：模块 B init_after A 时，B 的 tick 也排在 A 之后，
        # 这样同一调度轮里 B 能读到 A 本轮发布的数据，而不是上一轮的数据。
        ordered_tasks = self._ordered_tasks(modules)
        tasks = [self._task(task) for task in ordered_tasks]
        channels = [
            {key: value for key, value in topic.items() if key != "hooks"}
            for topic in self.graph.topics
        ]
        plan = {
            "version": PLAN_VERSION,
            "input_fingerprint": self.input_fingerprint,
            "task_order": [task["id"] for task in ordered_tasks],
            "tasks": tasks,
            "initialization": {"module_order": modules, "modules": init_modules},
            "shutdown": shutdown,
            "channels": channels,
            "resources": self._resources(tasks, channels),
        }
        if self.diagnostics:
            return None
        return plan

    def _ordered_tasks(self, module_order: list[str]) -> list[Mapping[str, object]]:
        by_module = {str(task["module"]): task for task in self.graph.tasks}
        ordered = [by_module[module] for module in module_order if module in by_module]
        seen = {str(task["id"]) for task in ordered}
        ordered.extend(
            sorted(
                (task for task in self.graph.tasks if str(task["id"]) not in seen),
                key=lambda task: str(task["id"]),
            )
        )
        return ordered

    def _module_order(self, modules: list[str]) -> list[str]:
        """module.init_after 的稳定拓扑序；无依赖时按模块 ID。"""
        members = set(modules)
        dependencies = {
            module: {item for item in self.nodes[module].get("init_after", []) if item in members}
            for module in modules
        }
        remaining = set(modules)
        ready = sorted(module for module in remaining if not dependencies[module])
        order: list[str] = []
        while remaining:
            if not ready:
                order.extend(sorted(remaining))
                break
            module = ready.pop(0)
            remaining.discard(module)
            order.append(module)
            for candidate in sorted(remaining):
                if dependencies[candidate] <= set(order) and candidate not in ready:
                    ready.append(candidate)
                    ready.sort()
        return order

    def _binding_order(self, module: str) -> list[str]:
        """模块内绑定初始化顺序：按连接依赖拓扑，平局按节点 ID。"""
        members = {
            node_id
            for node_id, node in self.nodes.items()
            if node.get("parent") == module and node.get("binding_status") != "not_applicable"
        }
        dependencies: dict[str, set[str]] = {node_id: set() for node_id in members}
        dependents: dict[str, list[str]] = {node_id: [] for node_id in members}
        for link in self.graph.links:
            if link.get("kind") != "connection":
                continue
            source = (link.get("from") or {}).get("node")
            target = (link.get("to") or {}).get("node")
            if source not in members or target not in members or source == target:
                continue
            if source in dependencies[target]:
                continue
            dependencies[target].add(source)
            dependents[source].append(target)
        remaining = set(members)
        ready = sorted(node_id for node_id in remaining if not dependencies[node_id])
        order: list[str] = []
        while remaining:
            if not ready:
                # 执行图环由 _topological 负责报错；这里只保证确定性，不静默丢失节点。
                order.extend(sorted(remaining))
                break
            node_id = ready.pop(0)
            if node_id not in remaining:
                continue
            remaining.discard(node_id)
            order.append(node_id)
            for dependent in sorted(dependents[node_id]):
                if dependent in remaining and dependencies[dependent] <= set(order):
                    if dependent not in ready:
                        ready.append(dependent)
                        ready.sort()
        return order

    def _init_task(self, module: str) -> dict | None:
        roots = sorted(
            node_id
            for node_id, node in self.nodes.items()
            if node["type"] == "task.init" and node.get("parent") == module
        )
        if not roots:
            return None
        root = roots[0]
        task_id = f"init/{module}/{root}"
        container = self._container(task_id, root, module)
        return {"id": task_id, **container}

    def _task(self, task: Mapping[str, object]) -> dict:
        task_id = str(task["id"])
        module = str(task["module"])
        root = task_id.split("/")[2]
        container = self._container(task_id, root, module)
        return {
            "id": task_id,
            "module": module,
            "config": dict(task["config"]),
            "entry": container["entry"],
            "previous_captures": container["previous_captures"],
            "inboxes": self._inboxes(task_id),
            "state_regions": self._state_regions(module) if task_id.startswith("task/") else [],
            "steps": container["steps"],
        }

    def _state_regions(self, module: str) -> list[dict]:
        groups: dict[str, dict[str, list[str]]] = {}
        for node_id, node in sorted(self.nodes.items()):
            if node.get("parent") != module or node["type"] not in STATE_TYPES:
                continue
            machine = node["props"].get("machine")
            if not isinstance(machine, str) or not machine:
                continue
            group = groups.setdefault(machine, {"states": [], "branches": []})
            group["states" if node["type"] == "state.state" else "branches"].append(node_id)

        regions: list[dict] = []
        for machine in sorted(groups):
            group = groups[machine]
            states = sorted(group["states"])
            branches = sorted(group["branches"])
            members = set(states) | set(branches)
            transitions: list[dict] = []
            outgoing: dict[tuple[str, str], list[Mapping]] = {}
            for link in self.graph.links:
                if link.get("kind") != "transition":
                    continue
                if (link.get("from") or {}).get("node") not in members:
                    continue
                outgoing.setdefault(
                    ((link.get("from") or {}).get("node"), (link.get("from") or {}).get("port")), []
                ).append(link)
            for state in states:
                for link in outgoing.get((state, "run"), []):
                    target = link.get("to") or {}
                    if self.nodes.get(target.get("node"), {}).get("type") == "state.state":
                        transitions.append(self._transition(link, state, target.get("node"), None))
                        continue
                    branch = target.get("node")
                    if self.nodes.get(branch, {}).get("type") != "state.branch":
                        continue
                    for port, prop in (("true", "true_event"), ("false", "false_event")):
                        event = self.nodes[branch]["props"].get(prop)
                        event = event if isinstance(event, str) and event else None
                        for terminal in outgoing.get((branch, port), []):
                            end = terminal.get("to") or {}
                            if self.nodes.get(end.get("node"), {}).get("type") != "state.state":
                                continue
                            transitions.append(self._transition(terminal, state, end.get("node"), event))
            initial = next(
                (state for state in states if self.nodes[state]["props"].get("initial") is True),
                states[0] if states else module,
            )
            regions.append(
                {
                    "id": f"machine/{module}/{machine}",
                    "initial_state": initial,
                    "states": states,
                    "events": sorted({item["event"] for item in transitions if item["event"] is not None}),
                    "transitions": sorted(transitions, key=lambda item: (item["priority"], item["id"])),
                }
            )
        return sorted(regions, key=lambda item: item["id"])

    @staticmethod
    def _transition(link: Mapping[str, object], source: str, target: object, event: str | None) -> dict:
        priority = link.get("priority", 0)
        if isinstance(priority, bool) or not isinstance(priority, int):
            priority = 0
        return {
            "id": link.get("id"),
            "from": source,
            "to": target,
            "event": event,
            "priority": priority,
        }

    def _inboxes(self, task_id: str) -> list[dict]:
        return [
            {
                "id": f"inbox/{node_id}",
                "subscriber_id": node_id,
                "topic_id": node["props"].get("topic_ref", ""),
            }
            for node_id, node in sorted(self.nodes.items())
            if node["type"] == "event.subscriber"
            and node.get("task_id") == task_id
        ]

    # ---- 任务内部 ---------------------------------------------------------
    def _container(self, task_id: str, root: str, module: str) -> dict:
        owned = sorted(
            node_id
            for node_id, node in self.nodes.items()
            if node.get("task_id") == task_id and node_id != root
        )
        executable = [
            node_id
            for node_id in owned
            if self.nodes[node_id]["type"] not in STRUCTURAL_TYPES
            and self.nodes[node_id]["type"] not in STATE_TYPES
        ]
        for node_id in owned:
            node = self.nodes[node_id]
            provider = provider_for_node(node)
            if node_id in executable and provider is not None and not provider.allow_init and task_id.startswith("init/"):
                self.error(
                    EFW0340,
                    f"算法节点 {node_id} 必须位于周期任务",
                    "把算法放到 task.tick 的执行链；初始化任务不生成周期算法状态",
                    "algorithm-in-init",
                    node_id=node_id,
                )
            if node_id in executable and provider is None:
                if node.get("execution_kind") == "runtime_algorithm":
                    implementation = node.get("implementation")
                    self.error(
                        EFW0340,
                        f"算法节点 {node_id} 的实现 {implementation or '缺失'} 尚未接入 EFW",
                        "使用 component_registry/algorithms 中已声明且已接入的 implementation",
                        "algorithm-implementation-unsupported",
                        node_id=node_id,
                    )
                else:
                    self.error(
                        EFW0340,
                        f"节点 {node_id} 类型 {node['type']} 的执行 Provider 尚未实现",
                        "使用已接入的执行 Provider；未知语义不能降级为通用 call",
                        "provider-not-supported",
                        node_id=node_id,
                    )
        order = self._topological(executable)
        steps = [self._step(node_id) for node_id in order if self._step_ready(node_id)]
        return {
            "entry": self._entry(root),
            "previous_captures": self._previous_captures(owned),
            "steps": steps,
        }

    def _entry(self, root: str) -> dict:
        node = self.nodes.get(root)
        if node is None:
            return {"node": root, "port": "tick"}
        ports = sorted(port["name"] for port in node["outputs"] if port["channel"] == EVENT)
        return {"node": root, "port": ports[0] if ports else "tick"}

    def _previous_captures(self, owned: list[str]) -> list[str]:
        captures: set[str] = set()
        for node_id in owned:
            for port in self.nodes[node_id]["inputs"]:
                for link in self.incoming.get((node_id, port["name"]), []):
                    if link.get("channel") != DATA or link.get("read", "current") != "previous":
                        continue
                    slot_id = self._source_slot(link)
                    if slot_id:
                        captures.add(slot_id)
        return sorted(captures)

    def _topological(self, executable: list[str]) -> list[str]:
        owned = set(executable)
        dependencies: dict[str, set[str]] = {node_id: set() for node_id in executable}
        dependents: dict[str, list[str]] = {node_id: [] for node_id in executable}
        for node_id in executable:
            for port in self.nodes[node_id]["inputs"]:
                for link in self.incoming.get((node_id, port["name"]), []):
                    if link.get("channel") == DATA and link.get("read", "current") == "previous":
                        continue
                    source = (link.get("from") or {}).get("node")
                    if source not in owned:
                        if link.get("channel") == DATA and link.get("read", "current") == "current":
                            self.error(
                                EFW0322,
                                f"{node_id}.{port['name']} 的 current 数据来自其他任务",
                                "current 数据依赖必须与消费者同属一个 task；跨任务请用 previous 或 topic",
                                "data-cross-task",
                                node_id=node_id,
                            )
                        continue
                    if source in dependencies[node_id]:
                        continue
                    dependencies[node_id].add(source)
                    dependents[source].append(node_id)
        remaining = set(executable)
        ready = sorted(node_id for node_id in remaining if not dependencies[node_id])
        order: list[str] = []
        while remaining:
            if not ready:
                self.error(
                    EFW0320,
                    "执行依赖存在环",
                    "去掉即时依赖回边；previous 读取不参与拓扑排序",
                    "dependency-cycle",
                    node_id=sorted(remaining)[0],
                )
                break
            node_id = ready.pop(0)
            if node_id not in remaining:
                continue
            remaining.discard(node_id)
            order.append(node_id)
            for dependent in sorted(dependents[node_id]):
                if dependent in remaining and dependencies[dependent] <= (set(order) | {node_id}):
                    if dependent not in ready:
                        ready.append(dependent)
                        ready.sort()
        return order

    def _step_ready(self, node_id: str) -> bool:
        node = self.nodes[node_id]
        provider = provider_for_node(node)
        return provider is not None and (not provider.binding or node.get("binding_status") == "valid")

    def _step(self, node_id: str) -> dict:
        node = self.nodes[node_id]
        inputs: list[dict] = []
        gate_sources: set[tuple[str, str]] = set()
        current_slots: set[str] = set()
        for port in node["inputs"]:
            links = self.incoming.get((node_id, port["name"]), [])
            if port["channel"] == EVENT:
                for link in links:
                    source = link.get("from") or {}
                    if isinstance(source.get("node"), str):
                        gate_sources.add((source["node"], str(source.get("port"))))
                continue
            for link in links:
                slot_id = self._source_slot(link)
                if slot_id is None:
                    continue
                read = link.get("read", "current")
                inputs.append({"port": port["name"], "slot_id": slot_id, "read": read})
                if read == "current":
                    current_slots.add(slot_id)
        if not gate_sources and not current_slots:
            self.error(
                EFW0303,
                f"节点 {node_id} 没有激活来源",
                "为节点接入 event 令牌或 current 数据输入",
                "no-activation",
                node_id=node_id,
            )
        if len(gate_sources) > 1:
            self.error(
                EFW0340,
                f"节点 {node_id} 需要多路 event 合并",
                "首版不提供通用 merge；改为单一路径或显式合并节点",
                "multi-event-gate",
                node_id=node_id,
            )
        if gate_sources:
            source = sorted(gate_sources)[0]
            gate: dict = {"kind": "event", "source": {"node": source[0], "port": source[1]}}
        else:
            gate = {"kind": "any_current", "slot_ids": sorted(current_slots)}
        self._check_required(node_id, node, inputs)
        if node["type"] == "event.publisher":
            payload = next((port for port in node["inputs"] if port["name"] == "payload"), None)
            hooks = self.topic_hooks.get(str(node["props"].get("topic_ref")))
            if (
                payload is not None
                and not any(item["port"] == "payload" for item in inputs)
                and not (hooks and hooks.get("publish"))
            ):
                self.error(
                    EFW0303,
                    f"发布节点 {node_id} 的 payload 未连接",
                    "非 void 话题必须把数据输出连接到 publisher.payload",
                    "publisher-payload-missing",
                    node_id=node_id,
                )
        events = sorted(port["name"] for port in node["outputs"] if port["channel"] == EVENT)
        provider = provider_for_node(node)
        if provider is None:
            # _container() reports the detailed diagnostic; this guard keeps the
            # plan builder from manufacturing a generic call for an unsupported node.
            op = {"kind": "unsupported"}
            success_event = None
        else:
            op = provider.plan_op(node)
            success_event = None if op.get("kind") == "branch" else ({"node": node_id, "port": events[0]} if events else None)
        return {
            "id": f"step/{node_id}",
            "node_id": node_id,
            "gate": gate,
            "inputs": sorted(inputs, key=lambda item: item["port"]),
            "outputs": self._outputs(node),
            "success_event": success_event,
            "op": op,
        }

    def _check_required(self, node_id: str, node: Mapping[str, object], inputs: list[dict]) -> None:
        connected = {item["port"] for item in inputs}
        for port in node["inputs"]:
            if port["channel"] != DATA or not port.get("required"):
                continue
            if port["name"] in connected:
                continue
            self.error(
                EFW0303,
                f"节点 {node_id} 的必需输入 {port['name']} 未连接",
                "补齐 data 连线或改用不带必需输入的组件",
                "required-input-missing",
                node_id=node_id,
            )

    def _outputs(self, node: Mapping[str, object]) -> list[str]:
        return sorted(
            port["slot_id"]
            for port in node["outputs"]
            if port["channel"] == DATA and "slot_id" in port
        )

    def _source_slot(self, link: Mapping[str, object]) -> str | None:
        source = link.get("from") or {}
        node = self.nodes.get(source.get("node"))
        if node is None:
            return None
        for port in node["outputs"]:
            if port["name"] == source.get("port"):
                return port.get("slot_id")
        return None

    def _resources(self, tasks: list[dict], channels: list[dict]) -> dict:
        known = 0
        unknown: list[str] = []
        for slot in self.graph.slots:
            size = SCALAR_BYTES.get(slot["value_type"])
            if size is None:
                unknown.append(slot["id"])
            else:
                known += size
        for channel in channels:
            size = SCALAR_BYTES.get(channel["payload_type"])
            if size is None:
                if channel["payload_type"] != "void":
                    unknown.append(channel["id"])
                continue
            known += size * (channel["capacity"] if channel["mode"] == "queue" else 1)
        return {
            "known_payload_bytes": known,
            "unknown_items": sorted(unknown),
            "task_count": len(tasks),
            "slot_count": len(self.graph.slots),
            "channel_count": len(channels),
            "context_count": len(self.graph.contexts),
        }


def build_plan(
    graph: ResolvedGraph, input_fingerprint: str
) -> tuple[dict | None, tuple[Diagnostic, ...]]:
    """返回 (plan, diagnostics)；有 error 时 plan 为 None（§17.4）。"""
    planner = _Planner(graph, input_fingerprint)
    plan = planner.build()
    return plan, tuple(sort_diagnostics(planner.diagnostics))
