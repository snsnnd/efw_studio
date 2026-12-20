import type { NodeTypeSpec } from './ComponentRegistry';

export function canCreateInGraph(spec: NodeTypeSpec, graphId: string | undefined): boolean {
  return spec.scope === 'both' || (graphId ? spec.scope === 'module' : spec.scope === 'root');
}

export function creationError(spec: NodeTypeSpec, graphId: string | undefined): string | null {
  if (canCreateInGraph(spec, graphId)) return null;
  return spec.scope === 'root' ? '该节点只能放在主蓝图' : '该节点必须放在模块内部';
}
