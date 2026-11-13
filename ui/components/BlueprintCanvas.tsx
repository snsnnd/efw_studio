import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react';
import { CATEGORIES, CATEGORY_COLOR, COMPONENTS, categoryOf, portValueTypeForC, type ComponentContract, type PortChannel } from '../registry';
import type { ComponentLink, ComponentNode, EfwModel, FunctionSymbol } from '../types';
import { BlueprintNode } from './BlueprintNode';
import { autoPlace, CARD_W, cardWidth, orderedPorts, parseLink, portPos, rowHeight } from './blueprintGeometry';

// 架构画布：QGraphicsView 式体验的 SVG 实现（照 studio 的 Qt 方案）——
// 左侧分类组件面板、中央可拖节点卡（类型主题色 + 端口点）、端口连线（data 实线带流动动画 / event 虚线）、
// 平移缩放、右侧描述符驱动的属性面板。节点坐标 x/y 是模型数据，随 efw.json 保存。

const GRID = 10;
const ID_PREFIX: Record<string, string> = {
  module: 'mod', 'system.action': 'sys', 'hal.gpio_in': 'gpio', 'sensor.custom': 'sensor',
  'sensor.imu': 'imu', 'sensor.encoder': 'enc', 'input.command': 'input',
  'processor.custom': 'proc', 'control.line': 'line', 'task.init': 'init', 'task.tick': 'task',
  'actuator.custom': 'act', 'actuator.motor': 'motor', 'ui.display': 'display', 'ui.service': 'ui',
  'telemetry.command': 'telemetry', 'telemetry.publish': 'telemetry',
  'event.publisher': 'pub', 'event.subscriber': 'sub', 'event.topic': 'topic', 'logic.if': 'if',
  'state.state': 'state', 'state.branch': 'branch',
};

function modulePorts(moduleId: string, components: ComponentNode[], direction: 'inputs' | 'outputs', prefix = '') {
  const ports: ComponentContract['inputs'] = [];
  const children = components.filter((child) => child.parent === moduleId);
  // Keep the existing topic ports first so saved blueprints retain stable port positions.
  for (const child of children) {
    const topic = String(child.props?.topic ?? '');
    const value_type = String(child.props?.payload_type ?? 'void') as ComponentContract['inputs'][number]['value_type'];
    if (direction === 'outputs' && child.type === 'event.publisher') {
      ports.push({ name: `publish_${prefix}${child.id}`, channel: 'event', value_type, topic, label: `发布 · ${topic || child.id}` });
      ports.push({ name: `publish_${prefix}${child.id}_payload`, channel: 'data', value_type, topic, label: `数据 · ${topic || child.id}` });
    } else if (direction === 'inputs' && child.type === 'event.subscriber') {
      ports.push({ name: `subscribe_${prefix}${child.id}`, channel: 'event', value_type, topic, label: `订阅 · ${topic || child.id}` });
      ports.push({ name: `subscribe_${prefix}${child.id}_payload`, channel: 'data', value_type, topic, label: `数据 · ${topic || child.id}` });
    }
  }
  for (const child of children) {
    if (child.type === 'module') {
      ports.push(...modulePorts(child.id, components, direction, `${prefix}${child.id}_`));
      continue;
    }
    const contract = COMPONENTS[child.type];
    for (const port of contract?.[direction] ?? []) {
      if (port.channel !== 'event') continue;
      ports.push({
        ...port,
        name: `${direction === 'inputs' ? 'input' : 'output'}_${prefix}${child.id}_${port.name}`,
        label: `${direction === 'inputs' ? '输入' : '输出'} · ${child.label || child.id} · ${port.label}`,
      });
    }
  }
  return ports;
}

function contractFor(node: ComponentNode, components: ComponentNode[], functions: FunctionSymbol[]): ComponentContract | undefined {
  const base = COMPONENTS[node.type];
  if (!base) return undefined;
  if (node.type === 'module') {
    return {
      ...base,
      inputs: modulePorts(node.id, components, 'inputs'),
      outputs: modulePorts(node.id, components, 'outputs'),
    };
  }
  if (node.type === 'event.publisher' || node.type === 'event.subscriber' || node.type === 'event.topic') {
    const topic = String(node.props?.topic ?? '');
    const value_type = String(node.props?.payload_type ?? 'void') as ComponentContract['inputs'][number]['value_type'];
    return {
      ...base,
      inputs: base.inputs.map((port) => ({ ...port, topic, value_type })),
      outputs: base.outputs.map((port) => ({ ...port, topic, value_type })),
    };
  }
  const binding = base.function_binding;
  const fnName = binding ? String(node.props?.[binding.property] ?? '') : '';
  const source = fnName ? functions.find((f) => f.name === fnName) : undefined;
  if (!base || !source || !binding) return base;

  const boundParams = binding.context === 'first_record_pointer' && source.params[0]?.context ? source.params.slice(1) : source.params;
  const inputs = binding.parameters === 'data_inputs' ? boundParams.map((p, i) => {
    const name = p.name || `arg${i}`;
    return { name, channel: 'data' as const, value_type: p.value_type ?? portValueTypeForC(p.type), label: `${name}: ${p.type}` };
  }) : [];
  const controlInputs = base.inputs.filter((port) => port.channel === 'event');
  const returnType = source.return_type.trim();
  const outputs = binding.return === 'data_output' ? base.outputs.map((p) => p.channel === 'data' && (!binding.output || p.name === binding.output)
    ? { ...p, value_type: source.value_type ?? portValueTypeForC(returnType), label: `${p.label}: ${returnType}` }
    : p) : base.outputs;
  return {
    ...base,
    inputs: binding.parameters === 'data_inputs' ? [...controlInputs, ...inputs] : base.inputs,
    outputs,
  };
}

function linkStillValid(link: ComponentLink, components: ComponentNode[], functions: FunctionSymbol[]): boolean {
  const sourceRef = parseLink(link.from);
  const targetRef = parseLink(link.to);
  const source = components.find((node) => node.id === sourceRef.id);
  const target = components.find((node) => node.id === targetRef.id);
  if (!source || !target || (source.parent ?? undefined) !== (target.parent ?? undefined)) return false;
  const sourcePort = contractFor(source, components, functions)?.outputs.find((port) => port.name === sourceRef.port);
  const targetPort = contractFor(target, components, functions)?.inputs.find((port) => port.name === targetRef.port);
  if (!sourcePort || !targetPort || sourcePort.channel !== targetPort.channel || sourcePort.value_type !== targetPort.value_type) return false;
  return !(sourcePort.topic !== targetPort.topic && (sourcePort.topic || targetPort.topic));
}

function stateLinkError(model: EfwModel, from: string, to: string): string | null {
  const components = model.components ?? [];
  const links = model.links ?? [];
  const sourceRef = parseLink(from);
  const targetRef = parseLink(to);
  const source = components.find((node) => node.id === sourceRef.id);
  const target = components.find((node) => node.id === targetRef.id);
  if (!source || !target || (source.parent ?? undefined) !== (target.parent ?? undefined)) return null;
  const sourceMachine = source.type === 'state.state' || source.type === 'state.branch' ? String(source.props?.machine ?? 'main') : '';
  const targetMachine = target.type === 'state.state' || target.type === 'state.branch' ? String(target.props?.machine ?? 'main') : '';
  if (!sourceMachine || sourceMachine !== targetMachine) return null;

  if (source.type === 'state.state' && sourceRef.port === 'run') {
    if (links.some((link) => link.from === from)) return '一个状态的 run 只能连接一个下游状态或分支';
    if (!((target.type === 'state.state' && targetRef.port === 'enter')
      || (target.type === 'state.branch' && targetRef.port === 'in'))) {
      return '状态的 run 只能连接到 state.enter 或 branch.in';
    }
  }
  if (source.type === 'state.branch' && (sourceRef.port === 'true' || sourceRef.port === 'false')) {
    if (links.some((link) => link.from === from)) return `分支的 ${sourceRef.port} 出口只能连接一个下游状态`;
    if (target.type !== 'state.state' || targetRef.port !== 'enter') return '分支出口只能连接到 state.enter';
    const other = sourceRef.port === 'true' ? 'false' : 'true';
    if (links.some((link) => link.from === `${source.id}.${other}` && link.to === to)) {
      return '同一个分支的 true 和 false 不能汇入同一个状态';
    }
  }
  if (target.type === 'state.state' && targetRef.port === 'enter'
      && source.type !== 'state.state' && source.type !== 'state.branch') {
    return 'state.enter 只能接收状态或分支的控制流';
  }
  return null;
}

function nextId(taken: string[], prefix: string): string {
  let i = 1;
  while (taken.includes(`${prefix}${i}`)) i++;
  return `${prefix}${i}`;
}

type Drag =
  | { mode: 'node'; id: string; dx: number; dy: number }
  | { mode: 'pan'; sx: number; sy: number; tx: number; ty: number }
  | { mode: 'link'; from: string; fromChannel: PortChannel; x: number; y: number }
  | null;

export function BlueprintCanvas({ model, parentId, locked, onChange, onEnterModule, onCreateModule, onSourcePropertyChange, focusNodeId, functions = [] }: {
  model: EfwModel;
  parentId?: string;                     // 当前所在层级（undefined = 主蓝图）
  locked: boolean;
  onChange: (mut: (m: EfwModel) => EfwModel) => void;
  onEnterModule: (id: string) => void;   // 双击 module 卡片进入其子蓝图
  onCreateModule: (moduleId: string, sourceDir: string) => void;
  onSourcePropertyChange: (functionName: string, property: string, value: number | boolean) => Promise<void>;
  focusNodeId?: string | null;
  functions?: FunctionSymbol[];           // 源码扫描出的 C 函数签名，生成动态函数卡片
}) {
  const components = model.components ?? [];
  const links = model.links ?? [];
  // 只显示当前层级的节点；连线两端必须同层
  const visible = useMemo(
    () => components.filter((c) => (c.parent ?? undefined) === parentId),
    [components, parentId],
  );
  const currentModule = parentId ? components.find((c) => c.id === parentId) : undefined;
  const sourceDir = parentId ? (currentModule?.source_dir || `src/${parentId}`) : undefined;
  const availableFunctions = useMemo(() => functions.filter((f) => {
    if (!f.efw?.exposed) return false;
     if (!sourceDir) return true;
    return f.scope === sourceDir || f.scope.startsWith(`${sourceDir}/`);
  }), [functions, sourceDir]);
  const parentById = useMemo(() => new Map(components.map((c) => [c.id, c.parent ?? undefined])), [components]);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const [view, setView] = useState({ tx: 40, ty: 20, k: 1 });
  const [selected, setSelected] = useState<{ kind: 'node'; id: string } | { kind: 'link'; id: number } | null>(null);
  const [drag, setDrag] = useState<Drag>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const dragRef = useRef<Drag>(null);
  dragRef.current = drag;

  const selectedNode = selected?.kind === 'node' ? components.find((c) => c.id === selected.id) : undefined;
  const selectedLinkIdx = selected?.kind === 'link' ? Number(selected.id) : -1;
  const selectedFunctionName = selectedNode ? COMPONENTS[selectedNode.type]?.function_binding?.property : undefined;
  const selectedFunction = selectedFunctionName
    ? availableFunctions.find((f) => f.name === String(selectedNode?.props?.[selectedFunctionName] ?? ''))
    : undefined;
  const selectedContract = selectedNode ? contractFor(selectedNode, components, availableFunctions) : undefined;
  const displayContracts = useMemo(() => new Map(
    visible.map((node) => [node.id, contractFor(node, components, availableFunctions)]),
  ), [visible, components, availableFunctions]);
  const displayNodes = useMemo(() => autoPlace(visible, displayContracts, components), [visible, displayContracts, components]);
  const layoutComponents = useMemo(() => {
    const positioned = new Map(displayNodes.map((node) => [node.id, node]));
    return components.map((node) => positioned.get(node.id) ?? node);
  }, [components, displayNodes]);
  const relatedIds = useMemo(() => {
    if (!selected) return new Set<string>();
    if (selected.kind === 'link') {
      const link = links[selected.id];
      return link ? new Set([parseLink(link.from).id, parseLink(link.to).id]) : new Set<string>();
    }
    const ids = new Set([selected.id]);
    for (const link of links) {
      if (parseLink(link.from).id === selected.id) ids.add(parseLink(link.to).id);
      if (parseLink(link.to).id === selected.id) ids.add(parseLink(link.from).id);
    }
    return ids;
  }, [links, selected]);

  const flashMsg = useCallback((text: string) => {
    setFlash(text);
    window.setTimeout(() => setFlash((cur) => (cur === text ? null : cur)), 2200);
  }, []);

  // ---- 模型操作 ----
  const addNode = useCallback((type: string) => {
    const list = model.components ?? [];
    const rect = wrapRef.current?.getBoundingClientRect();
    const wx = Math.round(((rect ? rect.width / 2 : 300) - view.tx) / view.k - CARD_W / 2);
    const wy = Math.round(((rect ? rect.height / 2 : 200) - view.ty) / view.k);
    const props: Record<string, number | string | undefined> = {};
    for (const p of COMPONENTS[type]?.props ?? []) if (p.default !== undefined) props[p.name] = p.default;
    const n = visible.length;
    const nx = wx - (wx % GRID) + (n % 4) * 220;
    const ny = wy - (wy % GRID) + Math.floor(n / 4) * 140;
    const prefix = ID_PREFIX[type] ?? 'node';
    const node: ComponentNode = {
      id: nextId(list.map((c) => c.id), prefix),
      type,
      // 错位摆放：横向 220（卡宽 200+小间距）、纵向 140，避免新卡盖住旧卡的端口
      x: nx, y: ny,
      props,
    };
    if (type === 'module') node.source_dir = `src/${node.id}`;
    if (type === 'state.state') {
      props.initial = visible.some((item) => item.type === 'state.state' && item.props?.initial === 'yes') ? 'no' : 'yes';
    }
    if (parentId !== undefined) node.parent = parentId;
    onChange((m) => ({ ...m, components: [...(m.components ?? []), node] }));
    if (type === 'module') onCreateModule(node.id, node.source_dir as string);

    // 新节点与当前层已有节点一起适配视口，避免端口被推到属性面板外。
    if (rect) {
      const nextComponents = [...components, node];
      const nextContracts = new Map(displayContracts);
      nextContracts.set(node.id, COMPONENTS[type]);
      const nodes = autoPlace([...visible, node], nextContracts, nextComponents);
      const placedNode = nodes.find((item) => item.id === node.id) ?? node;
      setView((v) => {
        const margin = 24;
        const minX = Math.min(...nodes.map((item) => item.x ?? 0));
        const maxX = Math.max(...nodes.map((item) => (item.x ?? 0) + CARD_W));
         const minY = Math.min(...nodes.map((item) => item.y ?? 0));
         const maxY = Math.max(...nodes.map((item) => (item.y ?? 0) + 140));
         const fitScale = Math.min(
           (rect.width - margin * 2) / Math.max(1, maxX - minX),
           (rect.height - margin * 2) / Math.max(1, maxY - minY),
           v.k,
         );
         const k = Math.max(0.4, fitScale);
        const fitX = (maxX - minX) * k <= rect.width - margin * 2;
        const fitY = (maxY - minY) * k <= rect.height - margin * 2;
        let tx = fitX ? rect.width / 2 - ((minX + maxX) / 2) * k : rect.width / 2 - ((node.x ?? 0) + CARD_W / 2) * k;
        let ty = fitY ? rect.height / 2 - ((minY + maxY) / 2) * k : rect.height / 2 - ((node.y ?? 0) + 70) * k;
        // SVG 可溢出视口，新增卡片必须先留在当前画布内。
         const nodeLeft = (placedNode.x ?? 0) * k + tx;
         const nodeRight = ((placedNode.x ?? 0) + CARD_W) * k + tx;
         const nodeTop = (placedNode.y ?? 0) * k + ty;
         const nodeBottom = ((placedNode.y ?? 0) + 140) * k + ty;
        if (nodeLeft < margin) tx += margin - nodeLeft;
        if (nodeRight > rect.width - margin) tx -= nodeRight - (rect.width - margin);
        if (nodeTop < margin) ty += margin - nodeTop;
        if (nodeBottom > rect.height - margin) ty -= nodeBottom - (rect.height - margin);
         return {
           k,
           tx,
           ty,
         };
      });
    }
  }, [model, onChange, onCreateModule, view, parentId, visible, components, displayContracts]);

  // 进入/返回层级时重置视图（照 Qt：每个图都有自己的视口起点）
  useEffect(() => {
    setView({ tx: 40, ty: 20, k: 1 });
    setSelected(null);
  }, [parentId]);

  const moveNode = useCallback((id: string, x: number, y: number) => {
    onChange((m) => ({ ...m, components: (m.components ?? []).map((c) => (c.id === id ? { ...c, x, y } : c)) }));
  }, [onChange]);

  const removeNode = useCallback((id: string) => {
    onChange((m) => {
      const comps = m.components ?? [];
      // 删除模块时连同其子蓝图里的所有后代一起删
      const doomed = new Set([id]);
      let grew = true;
      while (grew) {
        grew = false;
        for (const c of comps) {
          if (c.parent && doomed.has(c.parent) && !doomed.has(c.id)) { doomed.add(c.id); grew = true; }
        }
      }
      return {
        ...m,
        components: comps.filter((c) => !doomed.has(c.id)),
        links: (m.links ?? []).filter((l) => {
          const stale = (ref: string) => {
            const { id, port } = parseLink(ref);
            return doomed.has(id) || [...doomed].some((dead) => port === `publish_${dead}` || port === `subscribe_${dead}` || port.endsWith(`_${dead}`));
          };
          return !stale(l.from) && !stale(l.to);
        }),
      };
    });
    setSelected(null);
  }, [onChange]);

  const addLink = useCallback((from: string, to: string, channel: PortChannel) => {
    onChange((m) => {
      const semanticError = stateLinkError(m, from, to);
      if (semanticError) { flashMsg(semanticError); return m; }
      const exists = (m.links ?? []).some((l) => l.from === from && l.to === to);
      if (exists) { flashMsg('这条连线已存在'); return m; }
      const target = (m.links ?? []).find((l) => l.to === to);
      const targetNode = (m.components ?? []).find((node) => node.id === parseLink(to).id);
      const stateFanIn = targetNode?.type === 'state.state' && parseLink(to).port === 'enter';
      if (target && !stateFanIn) { flashMsg(`输入端口 ${to} 已有来源，先删除旧连线`); return m; }
      return { ...m, links: [...(m.links ?? []), { from, to } as ComponentLink] };
    });
  }, [onChange, flashMsg]);

  const removeLink = useCallback((idx: number) => {
    onChange((m) => ({ ...m, links: (m.links ?? []).filter((_, i) => i !== idx) }));
    setSelected(null);
  }, [onChange]);

  const setProp = useCallback((id: string, name: string, value: number | string | undefined) => {
    const components = (model.components ?? []).map((c) => (c.id === id ? { ...c, props: { ...(c.props ?? {}), [name]: value } } : c));
    const links = (model.links ?? []).filter((link) => linkStillValid(link, components, functions));
    const removed = (model.links ?? []).length - links.length;
    onChange((m) => ({ ...m, components, links }));
    if (removed > 0) flashMsg(`属性变化，已移除 ${removed} 条失效连线`);
  }, [flashMsg, functions, model.components, model.links, onChange]);

  const onNodeMouseDown = useCallback((event: ReactMouseEvent<SVGGElement>, node: ComponentNode) => {
    if (locked) return;
    const rect = wrapRef.current?.getBoundingClientRect();
    if (!rect) return;
    setSelected({ kind: 'node', id: node.id });
    const wx = (event.clientX - rect.left - view.tx) / view.k;
    const wy = (event.clientY - rect.top - view.ty) / view.k;
    setDrag({ mode: 'node', id: node.id, dx: wx - (node.x ?? 0), dy: wy - (node.y ?? 0) });
  }, [locked, view]);

  const onStartLink = useCallback((event: ReactMouseEvent<SVGCircleElement>, node: ComponentNode, port: ComponentContract['outputs'][number]) => {
    if (locked) return;
    event.stopPropagation();
    const rect = wrapRef.current?.getBoundingClientRect();
    const nextDrag: Drag = {
      mode: 'link',
      from: `${node.id}.${port.name}`,
      fromChannel: port.channel,
      x: rect ? (event.clientX - rect.left - view.tx) / view.k : 0,
      y: rect ? (event.clientY - rect.top - view.ty) / view.k : 0,
    };
    dragRef.current = nextDrag;
    setDrag(nextDrag);
  }, [locked, view]);

  // ---- 全局指针（拖节点/平移/连线拖拽都收敛到这里）----
  useEffect(() => {
    if (!drag) return;
    const onMove = (e: MouseEvent) => {
      const d = dragRef.current;
      const rect = wrapRef.current?.getBoundingClientRect();
      if (!d || !rect) return;
      if (d.mode === 'node') {
        const wx = (e.clientX - rect.left - view.tx) / view.k - d.dx;
        const wy = (e.clientY - rect.top - view.ty) / view.k - d.dy;
        // 无限画布：允许负坐标（照 Qt 方案，不做边界钳制），只做网格吸附
        moveNode(d.id, Math.round(wx / GRID) * GRID, Math.round(wy / GRID) * GRID);
      } else if (d.mode === 'pan') {
        setView((v) => ({ ...v, tx: d.tx + (e.clientX - d.sx), ty: d.ty + (e.clientY - d.sy) }));
      } else if (d.mode === 'link') {
        setDrag({ ...d, x: (e.clientX - rect.left - view.tx) / view.k, y: (e.clientY - rect.top - view.ty) / view.k });
      }
    };
    const onUp = (e: MouseEvent) => {
      const d = dragRef.current;
      if (d?.mode === 'link') {
        const el = (e.target as Element | null)?.closest?.('[data-port]') as HTMLElement | null;
        const spec = el?.dataset.port;
        if (spec) {
          const [id, side, , port, channel] = spec.split('|');
          const sourceNode = components.find((node) => node.id === parseLink(d.from).id);
          const targetNode = components.find((node) => node.id === id);
          const sourcePort = sourceNode && contractFor(sourceNode, components, availableFunctions)?.outputs.find((item) => item.name === parseLink(d.from).port);
          const targetPort = targetNode && contractFor(targetNode, components, availableFunctions)?.inputs.find((item) => item.name === port);
          if (side !== 'in') flashMsg('连线必须从输出端口接到输入端口');
          else if (channel !== d.fromChannel) flashMsg(`通信通道不匹配：${d.fromChannel} → ${channel}（data 接 data，event 接 event）`);
          else if (parentById.get(id) !== parentById.get(parseLink(d.from).id)) flashMsg('不能跨层级连线');
          else if (`${id}.${port}` === d.from) flashMsg('不能连到自己');
          else if (sourcePort?.value_type === 'unknown' || targetPort?.value_type === 'unknown') flashMsg('载荷类型未定义，不能连线');
          else if (sourcePort?.value_type !== targetPort?.value_type) flashMsg('载荷类型不匹配：请使用相同的 value_type');
           else if (sourcePort?.topic !== targetPort?.topic && (sourcePort?.topic || targetPort?.topic)) flashMsg('话题不匹配：请使用同一个话题');
           else if ((sourceNode?.type === 'module' || targetNode?.type === 'module')
             && sourceNode?.type !== 'event.topic' && targetNode?.type !== 'event.topic') flashMsg('模块通信端口必须经过话题总线');
            else addLink(d.from, `${id}.${port}`, d.fromChannel);
          } else {
            flashMsg('连线目标无效');
          }
      }
      setDrag(null);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    return () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
  }, [drag, view, moveNode, addLink, flashMsg, components, availableFunctions, parentById]);

  // ---- 键盘删除选中 ----
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Delete' && e.key !== 'Backspace') return;
      const el = document.activeElement;
      if (el && (el.tagName === 'INPUT' || el.tagName === 'SELECT' || el.tagName === 'TEXTAREA')) return;
      if (selected?.kind === 'node' && !locked) removeNode(selected.id);
      else if (selected?.kind === 'link' && !locked) removeLink(Number(selected.id));
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selected, locked, removeNode, removeLink]);

  const onWheel = useCallback((e: React.WheelEvent) => {
    e.preventDefault();
    const rect = wrapRef.current?.getBoundingClientRect();
    if (!rect) return;
    const cx = e.clientX - rect.left;
    const cy = e.clientY - rect.top;
    setView((v) => {
      const k = Math.min(2.5, Math.max(0.4, v.k * (e.deltaY < 0 ? 1.12 : 0.9)));
      return { k, tx: cx - ((cx - v.tx) / v.k) * k, ty: cy - ((cy - v.ty) / v.k) * k };
    });
  }, []);

  const zoomBy = useCallback((factor: number) => {
    const rect = wrapRef.current?.getBoundingClientRect();
    const cx = rect ? rect.width / 2 : 400;
    const cy = rect ? rect.height / 2 : 260;
    setView((v) => {
      const k = Math.min(2.5, Math.max(0.4, v.k * factor));
      return { k, tx: cx - ((cx - v.tx) / v.k) * k, ty: cy - ((cy - v.ty) / v.k) * k };
    });
  }, []);

  const resetView = useCallback(() => setView({ tx: 40, ty: 20, k: 1 }), []);

  // 侧栏树点击组件 → 选中并把视图居中到该节点
  useEffect(() => {
    if (!focusNodeId) return;
    const n = displayNodes.find((c) => c.id === focusNodeId);
    const rect = wrapRef.current?.getBoundingClientRect();
    if (!n || !rect) return;
    setSelected({ kind: 'node', id: n.id });
    setView((v) => ({
      k: v.k,
      tx: rect.width / 2 - ((n.x ?? 0) + CARD_W / 2) * v.k,
      ty: rect.height / 2 - ((n.y ?? 0) + 60) * v.k,
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusNodeId]);

  const edgePath = useCallback((x1: number, y1: number, x2: number, y2: number) => {
    const dx = Math.max(40, Math.abs(x2 - x1) * 0.4);
    return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
  }, []);

  const nodeById = useMemo(() => new Map(displayNodes.map((c) => [c.id, c])), [displayNodes]);
  const edges = useMemo(() => links.map((l, i) => {
    const s = parseLink(l.from);
    const t = parseLink(l.to);
    const sn = nodeById.get(s.id);
    const tn = nodeById.get(t.id);
    if (!sn || !tn) return null;
    const sourceContract = contractFor(sn, layoutComponents, availableFunctions);
    const targetContract = contractFor(tn, layoutComponents, availableFunctions);
    const outputs = sourceContract ? orderedPorts(sn, sourceContract, 'outputs', layoutComponents, links) : [];
    const inputs = targetContract ? orderedPorts(tn, targetContract, 'inputs', layoutComponents, links) : [];
    const oi = outputs.findIndex((p) => p.name === s.port);
    const ii = inputs.findIndex((p) => p.name === t.port);
    if (oi < 0 || ii < 0) return null;
    const channel = outputs[oi]?.channel ?? 'data';
    const a = portPos(sn, 'out', oi, cardWidth(sn, sourceContract, layoutComponents), rowHeight(sn, sourceContract, layoutComponents));
    const b = portPos(tn, 'in', ii, cardWidth(tn, targetContract, layoutComponents), rowHeight(tn, targetContract, layoutComponents));
    return { i, ref: l, channel, d: edgePath(a.x, a.y, b.x, b.y) };
  }).filter(Boolean) as { i: number; ref: ComponentLink; channel: PortChannel; d: string }[], [links, nodeById, edgePath, layoutComponents, availableFunctions]);

  const tempEdge = drag?.mode === 'link'
    ? (() => {
      const sn = nodeById.get(parseLink(drag.from).id);
      if (!sn) return null;
       const sourceContract = contractFor(sn, layoutComponents, availableFunctions);
       const outputs = sourceContract ? orderedPorts(sn, sourceContract, 'outputs', layoutComponents, links) : [];
       const oi = outputs.findIndex((p) => p.name === parseLink(drag.from).port);
       if (oi < 0) return null;
       const a = portPos(sn, 'out', oi, cardWidth(sn, sourceContract, layoutComponents), rowHeight(sn, sourceContract, layoutComponents));
       return { d: edgePath(a.x, a.y, drag.x, drag.y), channel: drag.fromChannel };
    })()
    : null;

  return (
    <div className="bp-arch">
      {!locked && (
        <aside className="bp-palette" aria-label="组件面板">
          <div className="bp-palette-head">
            <strong>组件库</strong>
            <span>点击加入当前画布</span>
          </div>
          <input className="bp-palette-search" placeholder="搜索组件…" aria-label="搜索组件"
            value={query} onChange={(e) => setQuery(e.target.value)} />
             {CATEGORIES.map(([cat, types]) => {
              const filtered = types.filter((t) => {
                const c = COMPONENTS[t];
                return !query.trim() || c.label.includes(query.trim()) || t.toLowerCase().includes(query.trim().toLowerCase());
              });
              const visibleTypes = filtered;
             if (!visibleTypes.length) return null;
            const open = !!query.trim() || !collapsed[cat];
            return (
              <div key={cat}>
                <button className="bp-palette-cat" onClick={() => setCollapsed((m) => ({ ...m, [cat]: !m[cat] }))}
                  title={open ? '折叠' : '展开'}>
                  <span className="chev">{open ? '▾' : '▸'}</span>
                  <span style={{ color: CATEGORY_COLOR[cat] }}>{cat}</span>
                </button>
                 {open && visibleTypes.map((t) => (
                  <button key={t} className="bp-palette-item" data-id={`palette-${t}`} disabled={locked}
                    title={`${COMPONENTS[t].label}（${t}）`} onClick={() => addNode(t)}>
                    <span className="dot" style={{ background: CATEGORY_COLOR[categoryOf(t)] }} />
                    {COMPONENTS[t].label}
                  </button>
                ))}
              </div>
            );
          })}
        </aside>
      )}

      <div className="bp-canvas-wrap">
        {flash && <p className="bp-flash" role="alert">{flash}</p>}
        <div
          ref={wrapRef} className="bp-canvas" data-id="bp-canvas"
          onMouseDown={(e) => {
            const t = e.target as Element;
            if (t === e.currentTarget || t.tagName === 'svg' || t.classList.contains('bp-grid')) {
              setSelected(null);
              setDrag({ mode: 'pan', sx: e.clientX, sy: e.clientY, tx: view.tx, ty: view.ty });
            }
          }}
          onWheel={onWheel}
        >
           <div className="bp-zoom">
            <button title="放大" onClick={() => zoomBy(1.2)}>+</button>
            <button title="缩小" onClick={() => zoomBy(0.9)}>−</button>
            <button title="重置视图" onClick={resetView}>重置</button>
             <span>{Math.round(view.k * 100)}%</span>
           </div>
           <div className="bp-canvas-guide">
             <strong>{parentId ? '模块内部执行链' : '系统级模块关系'}</strong>
             <span>实线 = 数据 · 虚线 = 事件 · 双击模块进入</span>
           </div>
           <svg className="bp-svg">
            <defs>
              <pattern id="bp-grid-pat" width={GRID * 2} height={GRID * 2} patternUnits="userSpaceOnUse">
                <circle cx={1} cy={1} r={1} className="bp-grid-dot" />
              </pattern>
            </defs>
            <g transform={`translate(${view.tx} ${view.ty}) scale(${view.k})`}>
              <rect className="bp-grid" x={-20000} y={-20000} width={40000} height={40000} fill="url(#bp-grid-pat)" />
               {edges.map((e) => (
                   <g key={e.i} className={`bp-edge is-${e.channel}${selectedLinkIdx === e.i ? ' is-selected' : ''}${relatedIds.size > 0 && (!relatedIds.has(parseLink(e.ref.from).id) || !relatedIds.has(parseLink(e.ref.to).id)) ? ' is-dimmed' : ''}`}
                   data-id={`bp-edge-${e.i}`}
                   onClick={() => !locked && setSelected({ kind: 'link', id: e.i })}>
                   <title>{e.ref.from} → {e.ref.to} · {e.channel}</title>
                   <path className="bp-edge-hit" d={e.d} />
                  <path className="bp-edge-line" d={e.d} />
                   {e.channel === 'data' && <path className="bp-edge-flow" d={e.d} />}
                </g>
              ))}
              {tempEdge && <path className={`bp-edge-temp is-${tempEdge.channel}`} d={tempEdge.d} />}
               {displayNodes.map((node) => {
                 const contract = displayContracts.get(node.id);
                 if (!contract) return null;
                 return (
                   <BlueprintNode
                     key={node.id}
                     node={node}
                     contract={contract}
                     components={layoutComponents}
                     links={links}
                     selected={selected?.kind === 'node' && selected.id === node.id}
                     dimmed={relatedIds.size > 0 && !relatedIds.has(node.id)}
                     locked={locked}
                     draggingChannel={drag?.mode === 'link' ? drag.fromChannel : undefined}
                     onNodeMouseDown={onNodeMouseDown}
                     onEnterModule={onEnterModule}
                     onStartLink={onStartLink}
                   />
                 );
               })}
           </g>
           </svg>
           {visible.length === 0 && (
             <div className="bp-empty-canvas">
                 <strong>{parentId ? '模块子蓝图为空' : '主蓝图为空'}</strong>
               <span>从左侧选择一个语义组件添加到画布</span>
             </div>
           )}
            <p className="bp-canvas-hint">拖节点移动 · 拖端口连线 · Delete 删除选中</p>
        </div>
      </div>

      <aside className="bp-props" aria-label="属性面板">
          {selectedNode ? (
            <>
               <div className="bp-props-head">
                 <b>{selectedNode.label || contractFor(selectedNode, components, availableFunctions)?.label || selectedNode.type}</b>
                 <span className="bp-note">{selectedNode.type}</span>
               </div>
               <label className="bp-field"><span>组件 ID</span>
                 <input className="bp-input id" value={selectedNode.id} aria-label="组件 ID" readOnly />
               </label>
               <label className="bp-field"><span>显示名称</span>
                 <input className="bp-input" value={selectedNode.label ?? ''} aria-label="显示名称" disabled={locked}
                   onChange={(e) => onChange((m) => ({
                     ...m, components: (m.components ?? []).map((c) => (c.id === selectedNode.id ? { ...c, label: e.target.value || undefined } : c)),
                    }))} />
               </label>
               {selectedNode.type === 'module' && (
                 <label className="bp-field"><span>源码目录</span>
                   <input className="bp-input id" value={selectedNode.source_dir ?? `src/${selectedNode.id}`} aria-label="源码目录" readOnly />
                 </label>
               )}
                {(contractFor(selectedNode, components, availableFunctions)?.props ?? []).map((p) => {
                 const v = selectedNode.props?.[p.name] ?? p.default;
                  const isFn = COMPONENTS[selectedNode.type]?.function_binding?.property === p.name;
                return (
                  <label key={p.name} className="bp-field">
                     <span>{p.label}{p.unit ? `（${p.unit}）` : ''}{isFn ? ' — 源码函数' : ''}</span>
                    {isFn ? (
                      <select className="bp-select" value={String(v ?? '')} aria-label={p.label} disabled={locked}
                        onChange={(e) => setProp(selectedNode.id, p.name, e.target.value)}>
                        <option value="">未绑定</option>
                        {availableFunctions.map((f) => <option key={f.name} value={f.name}>{f.name} · {f.file}:{f.line}</option>)}
                      </select>
                    ) : p.kind === 'select' ? (
                      <select className="bp-select" value={String(v ?? '')} aria-label={p.label} disabled={locked}
                        onChange={(e) => setProp(selectedNode.id, p.name, e.target.value)}>
                        {(p.options ?? []).map((o) => <option key={o} value={o}>{o}</option>)}
                      </select>
                    ) : (
                      <input className={`bp-input${p.kind === 'number' ? ' num' : ''}`} type={p.kind === 'number' ? 'number' : 'text'}
                        value={String(v ?? '')} aria-label={p.label} disabled={locked}
                         min={p.kind === 'number' && p.min !== undefined ? p.min : undefined}
                          max={p.kind === 'number' && p.max !== undefined ? p.max : undefined}
                          step={p.kind === 'number' && p.step !== undefined ? p.step : undefined}
                          onChange={(e) => setProp(selectedNode.id, p.name, p.kind === 'number'
                            ? (e.target.value === '' ? undefined : Number(e.target.value))
                            : e.target.value)} />
                    )}
                    {p.hint && <small className="bp-field-hint">{p.hint}</small>}
                  </label>
                 );
                })}
                {selectedContract && selectedContract.inputs.length > 1 && (
                  <label className="bp-field"><span>输入槽位顺序</span>
                    <input className="bp-input" value={String(selectedNode.props?.input_order ?? '')} aria-label="输入槽位顺序" disabled={locked}
                      placeholder="留空则按连线自动排序"
                      onChange={(e) => setProp(selectedNode.id, 'input_order', e.target.value)} />
                  </label>
                )}
                {selectedContract && selectedContract.outputs.length > 1 && (
                  <label className="bp-field"><span>输出槽位顺序</span>
                    <input className="bp-input" value={String(selectedNode.props?.output_order ?? '')} aria-label="输出槽位顺序" disabled={locked}
                      placeholder="留空则按连线自动排序"
                      onChange={(e) => setProp(selectedNode.id, 'output_order', e.target.value)} />
                  </label>
                )}
                {selectedFunction?.properties?.map((p) => (
                  <label key={`source-${p.name}`} className="bp-field">
                    <span>{p.label}{p.unit ? `（${p.unit}）` : ''} · 源码变量</span>
                    <input key={`${p.name}-${String(p.value)}`} className={`bp-input${p.value_type !== 'bool' ? ' num' : ''}`} type={p.value_type === 'bool' ? 'checkbox' : 'number'}
                      checked={p.value_type === 'bool' ? p.value === true : undefined}
                      defaultValue={p.value_type === 'bool' ? undefined : String(p.value ?? '')}
                      aria-label={p.label} disabled={locked || p.status !== 'ok'}
                      min={p.min} max={p.max} step={p.step}
                      onChange={(e) => {
                        if (p.value_type === 'bool') void onSourcePropertyChange(selectedFunction.name, p.name, e.target.checked)
                          .catch((error) => flashMsg(error instanceof Error ? error.message : String(error)));
                      }}
                      onBlur={(e) => {
                        if (p.value_type === 'bool') return;
                        const value = Number(e.target.value);
                        if (Number.isFinite(value)) void onSourcePropertyChange(selectedFunction.name, p.name, value)
                          .catch((error) => flashMsg(error instanceof Error ? error.message : String(error)));
                      }} />
                    {p.status !== 'ok' && <small className="bp-field-hint">源码变量绑定{p.status === 'missing' ? '不存在' : '不唯一'}，请修正函数实现。</small>}
                    {p.hint && <small className="bp-field-hint">{p.hint}</small>}
                  </label>
                ))}
                 {selectedFunction && (
                  <div className="bp-function-summary">
                    <b>已解析函数</b>
                    <code>{selectedFunction.return_type} {selectedFunction.name}({selectedFunction.params.map((p) => `${p.type} ${p.name}`).join(', ')})</code>
                    <small>{selectedFunction.file}:{selectedFunction.line}</small>
                    {selectedFunction.property_accesses && selectedFunction.property_accesses.length > 0 && (
                      <div className="bp-function-accesses">
                        <b>函数访问属性</b>
                        {selectedFunction.property_accesses.map((access) => {
                          const prop = COMPONENTS[selectedNode.type]?.props.find((item) => item.name === access.name);
                          const label = prop?.label ?? '运行时状态';
                          return <small key={access.name}>{label} · {access.name} · {access.type} · {access.mode}</small>;
                        })}
                      </div>
                    )}
                  </div>
                )}
              {selectedNode.type === 'module' && (
                <p className="bp-note">双击画布上的这张卡片，进入它的子蓝图。</p>
              )}
              <button className="bp-add" data-id="bp-del-node" disabled={locked} onClick={() => removeNode(selectedNode.id)}>删除这个组件</button>
            </>
          ) : selectedLinkIdx >= 0 && links[selectedLinkIdx] ? (
            <>
              <div className="bp-props-head"><b>连线</b></div>
              <p className="bp-note">{links[selectedLinkIdx].from} → {links[selectedLinkIdx].to}</p>
              <button className="bp-add" data-id="bp-del-link" disabled={locked} onClick={() => removeLink(selectedLinkIdx)}>删除连线</button>
            </>
          ) : (
            <p className="bp-note">从左侧面板添加组件；点击节点或连线查看属性。</p>
          )}
        </aside>
    </div>
  );
}
