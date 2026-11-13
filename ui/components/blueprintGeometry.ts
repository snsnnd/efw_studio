import { COMPONENTS, type ComponentContract } from '../registry';
import type { ComponentLink, ComponentNode } from '../types';

export const CARD_W = 200;
export const CARD_MAX_W = 360;
export const HEAD_H = 50;
export const PORT_GAP = 34;
export const PORT_R = 5;
export const PORT_TOP = HEAD_H + 34;

export type Port = ComponentContract['inputs'][number];

export function parseLink(ref: string): { id: string; port: string } {
  const [id = '', port = ''] = ref.split('.');
  return { id, port };
}

export function textLines(value: string, width: number, limit = 2): string[] {
  const chars = Array.from(value || '');
  const maxChars = Math.max(10, Math.floor((width - 24) / 8));
  const lines: string[] = [];
  for (let i = 0; i < chars.length && lines.length < limit; i += maxChars) {
    lines.push(chars.slice(i, i + maxChars).join(''));
  }
  return lines.length ? lines : [''];
}

export function nodeSummary(node: ComponentNode, c: ComponentContract | undefined, components: ComponentNode[]): string {
  if (node.type === 'module') {
    const count = components.filter((child) => child.parent === node.id).length;
    return `${count} 个节点 · ${node.source_dir || `src/${node.id}`}`;
  }
  if (node.type === 'event.publisher' || node.type === 'event.subscriber' || node.type === 'event.topic') {
    const topic = String(node.props?.topic ?? '未命名话题');
    const payload = String(node.props?.payload_type ?? 'void');
    const record = node.props?.payload_c_type ? ` · ${String(node.props.payload_c_type)}` : '';
    return `话题 · ${topic} · ${payload}${record}`;
  }
  if (node.type === 'task.tick') return `每 ${String(node.props?.period_ms ?? 10)} ms 触发`;
  if (node.type === 'task.init') return '启动时触发一次';
  if (node.type === 'state.state' || node.type === 'state.branch') return `状态组 · ${String(node.props?.machine ?? 'main')}`;
  const binding = c?.function_binding;
  const functionName = binding ? String(node.props?.[binding.property] ?? '') : '';
  return functionName ? `函数 · ${functionName}` : c?.label || node.type;
}

export function cardWidth(node: ComponentNode, c: ComponentContract | undefined, components: ComponentNode[]): number {
  const summary = nodeSummary(node, c, components);
  const texts = [node.label || c?.label || node.type, summary, ...(c?.inputs ?? []).map((p) => p.label), ...(c?.outputs ?? []).map((p) => p.label)];
  const longest = Math.max(...texts.map((text) => Array.from(text).length), 0);
  return Math.min(CARD_MAX_W, Math.max(CARD_W, 44 + longest * 8));
}

export function orderedPorts(
  node: ComponentNode,
  c: ComponentContract,
  direction: 'inputs' | 'outputs',
  components: ComponentNode[],
  links: ComponentLink[],
): Port[] {
  const orderKey = direction === 'inputs' ? 'input_order' : 'output_order';
  const manual = String(node.props?.[orderKey] ?? '').split(',').map((value) => value.trim()).filter(Boolean);
  const manualRank = new Map(manual.map((name, index) => [name, index]));
  const original = new Map(c[direction].map((port, index) => [port.name, index]));
  const linkedY = (port: string): number => {
    const link = links.find((item) => direction === 'inputs'
      ? item.to === `${node.id}.${port}`
      : item.from === `${node.id}.${port}`);
    if (!link) return Number.POSITIVE_INFINITY;
    const otherId = parseLink(direction === 'inputs' ? link.from : link.to).id;
    return components.find((item) => item.id === otherId)?.y ?? Number.POSITIVE_INFINITY;
  };
  return [...c[direction]].sort((a, b) => {
    const aManual = manualRank.get(a.name);
    const bManual = manualRank.get(b.name);
    if (aManual !== undefined || bManual !== undefined) {
      if (aManual === undefined) return 1;
      if (bManual === undefined) return -1;
      if (aManual !== bManual) return aManual - bManual;
    }
    const yDiff = linkedY(a.name) - linkedY(b.name);
    return yDiff || (original.get(a.name) ?? 0) - (original.get(b.name) ?? 0);
  });
}

export function rowHeight(node: ComponentNode, c: ComponentContract | undefined, components: ComponentNode[]): number {
  const width = cardWidth(node, c, components);
  const lineCount = Math.max(
    1,
    ...(c?.inputs ?? []).map((p) => textLines(p.label, width).length),
    ...(c?.outputs ?? []).map((p) => textLines(p.label, width).length),
  );
  return Math.max(PORT_GAP, lineCount * 13 + 8);
}

export function cardHeight(node: ComponentNode, c: ComponentContract | undefined, components: ComponentNode[]): number {
  const ports = Math.max(c?.inputs.length ?? 0, c?.outputs.length ?? 0);
  return PORT_TOP + ports * rowHeight(node, c, components) + (ports ? 8 : 12);
}

export function portPos(node: ComponentNode, side: 'in' | 'out', index: number, width: number, gap: number) {
  return {
    x: (node.x ?? 0) + (side === 'out' ? width : 0),
    y: (node.y ?? 0) + PORT_TOP + index * gap,
  };
}

export function portTitle(port: Port, side: 'in' | 'out'): string {
  const direction = side === 'in' ? '输入' : '输出';
  const topic = port.topic ? `\n话题：${port.topic}` : '';
  return `${direction}槽位：${port.label}（${port.name}）\n通道：${port.channel}\n类型：${port.value_type}${topic}`;
}

export function displayName(node: ComponentNode, c: ComponentContract | undefined): string {
  if (node.label) return node.label;
  const binding = c?.function_binding;
  const functionName = binding ? String(node.props?.[binding.property] ?? '') : '';
  return functionName || c?.label || node.type;
}

export function autoPlace(
  nodes: ComponentNode[],
  contracts: Map<string, ComponentContract | undefined>,
  components: ComponentNode[],
): ComponentNode[] {
  const placed: ComponentNode[] = [];
  for (const [index, node] of nodes.entries()) {
    const c = contracts.get(node.id);
    const width = cardWidth(node, c, components);
    const height = cardHeight(node, c, components);
    const candidate = { ...node, x: node.x ?? 40 + (index % 4) * 240, y: node.y ?? 64 + Math.floor(index / 4) * 170 };
    let tries = 0;
    while (placed.some((other) => {
      const otherC = contracts.get(other.id);
      const otherWidth = cardWidth(other, otherC, components);
      const otherHeight = cardHeight(other, otherC, components);
      return candidate.x! < other.x! + otherWidth + 28
        && candidate.x! + width + 28 > other.x!
        && candidate.y! < other.y! + otherHeight + 28
        && candidate.y! + height + 28 > other.y!;
    }) && tries < 100) {
      candidate.y = (candidate.y ?? 0) + 34;
      tries++;
    }
    placed.push(candidate);
  }
  return placed;
}
