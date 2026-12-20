import type {
  BlueprintLayout, V2Diagnostic, V2Link, V2ModelComponent, V2ResolvedNode, V2ResolvedPort,
} from '../types';

// v2 画布适配层：resolved 是端口权威，layout 只提供坐标/视图。
// 纯函数、无 React，便于在页面与测试之间复用。

export const NODE_W = 220;
export const NODE_HEAD = 48;
export const NODE_ROW = 24;
export const NODE_PAD = 26;
export const NODE_GAP_X = 240;
export const NODE_GAP_Y = 160;
export const ROOT_VIEW = { tx: 40, ty: 20, scale: 1 };

export interface CanvasPort {
  name: string;
  label: string;
  description?: string;
  channel: 'data' | 'event';
  valueType: string;
  required: boolean;
  slotId?: string;
  topicId?: string;
}

export interface CanvasNode {
  id: string;
  type: string;
  label: string;
  description?: string;
  parent?: string;
  taskId?: string;
  role?: string;
  x: number;
  y: number;
  collapsed?: boolean;
  inputs: CanvasPort[];
  outputs: CanvasPort[];
  bindingStatus?: string;
  errorCount: number;
  warnCount: number;
}

export interface CanvasLink extends V2Link {
  errorCount: number;
  warnCount: number;
}

export interface CanvasView { tx: number; ty: number; scale: number }

export interface CanvasModule { id: string; label: string }

export interface CanvasModel {
  graphId?: string;
  nodes: CanvasNode[];
  links: CanvasLink[];
  view: CanvasView;
  modules: CanvasModule[];
  errorCount: number;
  warnCount: number;
}

export function nodeHeight(node: { inputs: unknown[]; outputs: unknown[] }): number {
  return NODE_HEAD + Math.max(node.inputs.length, node.outputs.length, 1) * NODE_ROW + NODE_PAD;
}

export function portPosition(node: CanvasNode, direction: 'in' | 'out', index: number): { x: number; y: number } {
  return {
    x: direction === 'in' ? node.x : node.x + NODE_W,
    y: node.y + NODE_HEAD + index * NODE_ROW + NODE_ROW / 2,
  };
}

export function defaultPosition(index: number): { x: number; y: number } {
  return {
    x: 40 + (index % 4) * NODE_GAP_X,
    y: 40 + Math.floor(index / 4) * NODE_GAP_Y,
  };
}

export function buildCanvasModel(input: {
  model: Record<string, unknown>;
  resolved: Record<string, unknown> | null | undefined;
  layout: BlueprintLayout;
  graphId?: string;
  diagnostics?: V2Diagnostic[];
}): CanvasModel {
  const { model, resolved, layout, graphId, diagnostics = [] } = input;
  const components = asComponents(model.components);
  const resolvedNodes = asResolvedNodes(resolved?.nodes);
  const resolvedById = new Map(resolvedNodes.map((node) => [node.id, node]));
  const visible = components
    .filter((component) => (component.parent ?? undefined) === graphId)
    .sort((a, b) => a.id.localeCompare(b.id));
  const visibleIds = new Set(visible.map((component) => component.id));

  const nodes: CanvasNode[] = visible.map((component, index) => {
    const resolvedNode = resolvedById.get(component.id);
    const positioned = layout.nodes[component.id];
    const fallback = defaultPosition(index);
    return {
      id: component.id,
      type: component.type,
      label: nodeLabel(component),
      ...(resolvedNode?.description ? { description: resolvedNode.description } : {}),
      parent: component.parent,
      taskId: resolvedNode?.task_id,
      role: resolvedNode?.role,
      x: positioned?.x ?? fallback.x,
      y: positioned?.y ?? fallback.y,
      collapsed: positioned?.collapsed,
      inputs: toPorts(resolvedNode?.inputs, 'inputs'),
      outputs: toPorts(resolvedNode?.outputs, 'outputs'),
      bindingStatus: resolvedNode?.binding_status,
      errorCount: 0,
      warnCount: 0,
    };
  });
  const nodeById = new Map(nodes.map((node) => [node.id, node]));

  const links: CanvasLink[] = asLinks(model.links)
    .filter((link) => visibleIds.has(link.from.node) && visibleIds.has(link.to.node))
    .map((link) => ({
      ...link,
      errorCount: 0,
      warnCount: 0,
    }));

  const counters = new Map<string, { errors: number; warns: number }>();
  const bump = (id: string | null | undefined, level: string) => {
    if (!id) return;
    const current = counters.get(id) ?? { errors: 0, warns: 0 };
    if (level === 'error') current.errors += 1;
    else if (level === 'warn') current.warns += 1;
    counters.set(id, current);
  };
  for (const item of diagnostics) {
    bump(item.node_id, item.level);
    bump(item.link_id, item.level);
  }
  for (const node of nodes) {
    const hits = counters.get(node.id);
    if (hits) { node.errorCount = hits.errors; node.warnCount = hits.warns; }
  }
  for (const link of links) {
    const hits = counters.get(link.id);
    if (hits) { link.errorCount = hits.errors; link.warnCount = hits.warns; }
  }

  const modules = components
    .filter((component) => component.type === 'module')
    .map((component) => ({ id: component.id, label: component.label || component.id }))
    .sort((a, b) => a.id.localeCompare(b.id));
  const view = graphId ? (layout.views[graphId] ?? ROOT_VIEW) : ROOT_VIEW;

  return {
    graphId,
    nodes,
    links,
    view,
    modules,
    errorCount: diagnostics.filter((item) => item.level === 'error').length,
    warnCount: diagnostics.filter((item) => item.level === 'warn').length,
  };
}

export interface CanvasFocusTarget {
  nodeId?: string;
  linkId?: string;
  token: number;
}

export interface CanvasNavigationTarget {
  kind: 'node' | 'link';
  id: string;
  graphId: string | undefined;
  nodeIds: string[];
  message?: string;
}

export function resolveCanvasTarget(
  model: Record<string, unknown>,
  resolved: Record<string, unknown> | null | undefined,
  target: { nodeId?: string; linkId?: string },
): CanvasNavigationTarget | null {
  const components = asComponents(model.components);
  const byId = new Map(components.map((node) => [node.id, node]));
  const nodeTarget = (id: string): CanvasNavigationTarget | null => {
    const node = byId.get(id);
    if (!node || (node.parent && byId.get(node.parent)?.type !== 'module')) return null;
    return { kind: 'node', id, graphId: node.parent ?? undefined, nodeIds: [id] };
  };
  if (target.nodeId) {
    const node = nodeTarget(target.nodeId);
    if (node) return node;
  }
  const link = asLinks(model.links).find((item) => item.id === target.linkId);
  if (!link) return null;
  const from = nodeTarget(link.from.node);
  const to = nodeTarget(link.to.node);
  const resolvedNodes = asResolvedNodes(resolved?.nodes);
  const output = toPorts(resolvedNodes.find((node) => node.id === link.from.node)?.outputs, 'outputs');
  const input = toPorts(resolvedNodes.find((node) => node.id === link.to.node)?.inputs, 'inputs');
  if (from && to && from.graphId === to.graphId
    && output.some((port) => port.name === link.from.port)
    && input.some((port) => port.name === link.to.port)) {
    return { kind: 'link', id: link.id, graphId: from.graphId, nodeIds: [...new Set([...from.nodeIds, ...to.nodeIds])] };
  }
  const fallback = from ?? to;
  return fallback ? { ...fallback, message: '连线无法在同一图层完整显示，已定位到可用端点。' } : null;
}

export function withNodePosition(layout: BlueprintLayout, id: string, x: number, y: number): BlueprintLayout {
  return {
    ...layout,
    nodes: { ...layout.nodes, [id]: { ...layout.nodes[id], x, y } },
  };
}

export function withView(layout: BlueprintLayout, graphId: string | undefined, view: CanvasView): BlueprintLayout {
  if (!graphId) return layout;
  return { ...layout, views: { ...layout.views, [graphId]: view } };
}

export function uniqueLinkId(model: Record<string, unknown>): string {
  const taken = new Set(asLinks(model.links).map((link) => link.id));
  let index = 1;
  while (taken.has(`link_${index}`)) index += 1;
  return `link_${index}`;
}

/** 当前层级节点的稳定边界，供自动适配视口使用。 */
export function contentBounds(nodes: CanvasNode[]): { minX: number; minY: number; maxX: number; maxY: number } {
  if (!nodes.length) return { minX: 0, minY: 0, maxX: NODE_W, maxY: NODE_HEAD };
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const node of nodes) {
    minX = Math.min(minX, node.x);
    minY = Math.min(minY, node.y);
    maxX = Math.max(maxX, node.x + NODE_W);
    maxY = Math.max(maxY, node.y + nodeHeight(node));
  }
  return { minX, minY, maxX, maxY };
}

function asComponents(value: unknown): V2ModelComponent[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is V2ModelComponent => (
    !!item && typeof item === 'object'
    && typeof (item as { id?: unknown }).id === 'string'
    && typeof (item as { type?: unknown }).type === 'string'
  ));
}

function asResolvedNodes(value: unknown): V2ResolvedNode[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is V2ResolvedNode => (
    !!item && typeof item === 'object' && typeof (item as { id?: unknown }).id === 'string'
  ));
}

function asLinks(value: unknown): V2Link[] {
  if (!Array.isArray(value)) return [];
  const result: V2Link[] = [];
  for (const item of value) {
    if (!item || typeof item !== 'object') continue;
    const raw = item as Partial<V2Link>;
    if (typeof raw.id !== 'string') continue;
    if (!raw.from || !raw.to || typeof raw.from.node !== 'string' || typeof raw.to.node !== 'string') continue;
    if (typeof raw.from.port !== 'string' || typeof raw.to.port !== 'string') continue;
    result.push({
      id: raw.id,
      kind: raw.kind === 'transition' ? 'transition' : 'connection',
      channel: raw.channel === 'data' ? 'data' : 'event',
      from: { node: raw.from.node, port: raw.from.port },
      to: { node: raw.to.node, port: raw.to.port },
      ...(raw.read === 'previous' ? { read: 'previous' as const } : raw.read === 'current' ? { read: 'current' as const } : {}),
      ...(typeof raw.priority === 'number' ? { priority: raw.priority } : {}),
    });
  }
  return result;
}

function toPorts(value: unknown, key: 'inputs' | 'outputs'): CanvasPort[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter((item): item is V2ResolvedPort => !!item && typeof item === 'object' && typeof (item as { name?: unknown }).name === 'string')
    .map((port) => ({
      name: port.name,
      label: port.label || port.name,
      ...(typeof port.description === 'string' && port.description
        ? { description: port.description }
        : {}),
      channel: port.channel === 'data' ? 'data' as const : 'event' as const,
      valueType: String(port.value_type ?? ''),
      required: !!port.required,
      slotId: port.slot_id,
      topicId: port.topic_id,
    } satisfies CanvasPort));
}

function nodeLabel(component: V2ModelComponent): string {
  if (component.label) return component.label;
  const name = component.props?.name;
  if (component.type === 'event.topic' && typeof name === 'string' && name) return name;
  return component.id;
}
