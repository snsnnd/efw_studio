import type { BlueprintLayout, V2ModelComponent } from '../types';
import { creationError } from '../registry/creationPolicy';
import { getNodeType, type NodeTypeSpec } from '../registry/ComponentRegistry';
export { NODE_TYPES, nodeTypesFor } from '../registry/ComponentRegistry';
export type { NodeTypeSpec } from '../registry/ComponentRegistry';

// v2 蓝图交互辅助层。模型语义由 Service 的 blueprint.apply 负责；这里仅提供
// 视图读取、创建前策略检查和高频布局交互所需的纯辅助函数。

export interface BlueprintDocument {
  model: Record<string, unknown>;
  layout: BlueprintLayout;
}

export interface AddNodeResult {
  id: string;
}

export function asComponents(model: Record<string, unknown>): V2ModelComponent[] {
  return Array.isArray(model.components) ? model.components as V2ModelComponent[] : [];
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

/** 创建前只做 UI 策略检查；默认值、布局和模型写入由 Service 统一决定。 */
export function prepareComponentInsert(
  model: Record<string, unknown>,
  graphId: string | undefined,
  type: string,
  spec?: NodeTypeSpec,
): AddNodeResult | { error: string } {
  const resolvedSpec = spec ?? getNodeType(type);
  if (!resolvedSpec) return { error: `未知节点类型：${type}` };
  const scopeError = creationError(resolvedSpec, graphId);
  if (scopeError) return { error: scopeError };
  return { id: uniqueComponentId(model, type) };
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
