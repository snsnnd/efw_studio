import type { BlueprintLayout, V2Link, V2ModelComponent } from '../types';
import { defaultPosition, NODE_GAP_X, NODE_GAP_Y } from './v2CanvasModel';

// v2 蓝图编辑的纯逻辑层。界面只改 model/layout 的不可变副本，
// 保存、撤销栈和历史边界由 useV2Blueprint 负责。

export interface BlueprintDocument {
  model: Record<string, unknown>;
  layout: BlueprintLayout;
}

export interface AddNodeResult extends BlueprintDocument {
  id: string;
  component: V2ModelComponent;
}

export interface NodeTypeSpec {
  type: string;
  label: string;
  category: string;
  scope: 'root' | 'module' | 'both';
}

export const NODE_TYPES: NodeTypeSpec[] = [
  { type: 'module', label: '业务模块', category: '系统结构', scope: 'root' },
  { type: 'event.topic', label: '话题总线', category: '通信', scope: 'root' },
  { type: 'task.tick', label: '周期任务', category: '系统结构', scope: 'module' },
  { type: 'task.init', label: '启动任务', category: '系统结构', scope: 'module' },
  { type: 'sensor.custom', label: '自定义传感器', category: '输入设备', scope: 'module' },
  { type: 'processor.custom', label: '自定义处理', category: '处理逻辑', scope: 'module' },
  { type: 'actuator.custom', label: '自定义执行器', category: '输出设备', scope: 'module' },
  { type: 'system.action', label: '系统动作', category: '动作', scope: 'module' },
  { type: 'logic.if', label: '条件分支', category: '处理逻辑', scope: 'module' },
  { type: 'event.publisher', label: '事件发布者', category: '通信', scope: 'module' },
  { type: 'event.subscriber', label: '事件订阅者', category: '通信', scope: 'module' },
  { type: 'state.state', label: '状态', category: '状态机', scope: 'module' },
  { type: 'state.branch', label: '状态分支', category: '状态机', scope: 'module' },
];

export function nodeTypesFor(graphId: string | undefined): NodeTypeSpec[] {
  const scope = graphId ? 'module' : 'root';
  return NODE_TYPES.filter((item) => item.scope === scope || item.scope === 'both');
}

export function asComponents(model: Record<string, unknown>): V2ModelComponent[] {
  return Array.isArray(model.components) ? model.components as V2ModelComponent[] : [];
}

export function asLinks(model: Record<string, unknown>): V2Link[] {
  return Array.isArray(model.links) ? model.links as V2Link[] : [];
}

/** 保证组件 ID 在全局唯一，而不是仅当前画布唯一。 */
export function uniqueComponentId(model: Record<string, unknown>, type: string): string {
  const taken = new Set(asComponents(model).map((component) => component.id));
  const base = type.replace(/[^a-z0-9]+/gi, '_').replace(/^_+|_+$/g, '').toLowerCase() || 'node';
  if (!taken.has(base)) return base;
  let index = 2;
  while (taken.has(`${base}_${index}`)) index += 1;
  return `${base}_${index}`;
}

function uniqueTopicName(model: Record<string, unknown>, base: string): string {
  const names = new Set(asComponents(model)
    .filter((component) => component.type === 'event.topic')
    .map((component) => String(component.props?.name ?? ''))
    .filter(Boolean));
  if (!names.has(base)) return base;
  let index = 2;
  while (names.has(`${base}_${index}`)) index += 1;
  return `${base}_${index}`;
}

function firstTopic(model: Record<string, unknown>): string {
  return asComponents(model).find((component) => component.type === 'event.topic')?.id ?? '';
}

function hasInitialState(model: Record<string, unknown>, parent: string, machine: string): boolean {
  return asComponents(model).some((component) => (
    component.type === 'state.state'
    && component.parent === parent
    && component.props?.machine === machine
    && component.props?.initial === true
  ));
}

function defaultProps(
  model: Record<string, unknown>,
  type: string,
  parent: string,
  id: string,
  tickMs: number,
): Record<string, string | number | boolean> | undefined {
  if (type === 'task.tick') {
    const period = Math.max(1, Math.ceil(10 / tickMs) * tickMs);
    return { period_ms: period, deadline_ms: period };
  }
  if (type === 'event.topic') {
    const name = uniqueTopicName(model, id);
    return { name, mode: 'latest', payload_type: 'void' };
  }
  if (type === 'event.publisher' || type === 'event.subscriber') {
    return { topic_ref: firstTopic(model) };
  }
  if (type === 'state.state') {
    const machine = 'main';
    return { machine, initial: !hasInitialState(model, parent, machine) };
  }
  if (type === 'state.branch') {
    return { machine: 'main', true_event: '', false_event: '' };
  }
  return undefined;
}

/** 在当前图层里找第一个没有节点占用的网格位置（包含未写 layout 的默认坐标）。 */
export function freePosition(layout: BlueprintLayout, visible: V2ModelComponent[]): { x: number; y: number } {
  const ordered = [...visible].sort((a, b) => a.id.localeCompare(b.id));
  const used = new Set(ordered.map((component, index) => {
    const point = layout.nodes[component.id] ?? defaultPosition(index);
    return `${point.x},${point.y}`;
  }));
  for (let index = 0; index < 4096; index += 1) {
    const point = defaultPosition(index);
    if (!used.has(`${point.x},${point.y}`)) return point;
  }
  const last = defaultPosition(visible.length);
  return { x: last.x + NODE_GAP_X, y: last.y + NODE_GAP_Y };
}

export function addComponent(
  doc: BlueprintDocument,
  graphId: string | undefined,
  type: string,
  options: { tickMs?: number } = {},
): AddNodeResult | { error: string } {
  const spec = NODE_TYPES.find((item) => item.type === type);
  if (!spec) return { error: `未知节点类型：${type}` };
  if (spec.scope === 'root' && graphId) return { error: '该节点只能放在主蓝图' };
  if (spec.scope === 'module' && !graphId) return { error: '该节点必须放在模块内部' };

  const model = doc.model;
  const id = uniqueComponentId(model, type);
  const parent = graphId;
  const tickMs = Math.max(1, Math.floor(options.tickMs ?? 1));
  const props = defaultProps(model, type, parent ?? '', id, tickMs);
  const component: V2ModelComponent = {
    id,
    type,
    ...(props ? { props } : {}),
    ...(parent ? { parent } : {}),
    ...(type === 'module' ? { source_dir: `src/${id}` } : {}),
  };

  const visible = asComponents(model).filter((item) => (item.parent ?? undefined) === graphId);
  const position = freePosition(doc.layout, visible);
  const layout: BlueprintLayout = {
    ...doc.layout,
    nodes: { ...doc.layout.nodes, [id]: { x: position.x, y: position.y } },
    views: type === 'module' ? { ...doc.layout.views } : doc.layout.views,
  };
  const nextModel = { ...model, components: [...asComponents(model), component] };
  return { model: nextModel, layout, id, component };
}

export interface DeleteResult extends BlueprintDocument {
  removed: string[];
}

function descendants(model: Record<string, unknown>, ids: Set<string>): Set<string> {
  const result = new Set(ids);
  let changed = true;
  while (changed) {
    changed = false;
    for (const component of asComponents(model)) {
      if (component.parent && result.has(component.parent) && !result.has(component.id)) {
        result.add(component.id);
        changed = true;
      }
    }
  }
  return result;
}

/** 删除节点时级联子模块、连线、布局与 init_after 引用；不会触碰用户源码。 */
export function deleteNodes(doc: BlueprintDocument, ids: Iterable<string>): DeleteResult {
  const requested = new Set(ids);
  if (requested.size === 0) return { ...doc, removed: [] };
  const existing = new Set(asComponents(doc.model).map((component) => component.id));
  const target = descendants(doc.model, new Set([...requested].filter((id) => existing.has(id))));
  if (target.size === 0) return { ...doc, removed: [] };

  const components = asComponents(doc.model)
    .filter((component) => !target.has(component.id))
    .map((component) => {
      if (!component.init_after?.length) return component;
      const initAfter = component.init_after.filter((id) => !target.has(id));
      if (initAfter.length === component.init_after.length) return component;
      return { ...component, init_after: initAfter };
    });
  const links = asLinks(doc.model).filter((link) => !target.has(link.from.node) && !target.has(link.to.node));
  const nodes = Object.fromEntries(Object.entries(doc.layout.nodes).filter(([id]) => !target.has(id)));
  const views = Object.fromEntries(Object.entries(doc.layout.views).filter(([id]) => !target.has(id)));

  return {
    model: { ...doc.model, components, links },
    layout: { ...doc.layout, nodes, views },
    removed: [...target],
  };
}

export function deleteLink(doc: BlueprintDocument, id: string): BlueprintDocument | null {
  const links = asLinks(doc.model);
  const next = links.filter((link) => link.id !== id);
  if (next.length === links.length) return null;
  return { model: { ...doc.model, links: next }, layout: doc.layout };
}

export function moveNodes(
  layout: BlueprintLayout,
  positions: Record<string, { x: number; y: number }>,
): BlueprintLayout {
  if (Object.keys(positions).length === 0) return layout;
  const nodes = { ...layout.nodes };
  for (const [id, point] of Object.entries(positions)) {
    nodes[id] = { ...nodes[id], x: point.x, y: point.y };
  }
  return { ...layout, nodes };
}
