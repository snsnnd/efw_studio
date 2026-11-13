import { useState } from 'react';
import { CATEGORY_COLOR, COMPONENTS, categoryOf } from '../registry';
import { ChevronDownIcon, ChevronRightIcon, DiagramIcon } from './icons';
import type { ComponentNode, EfwModel } from '../types';

// 蓝图导航树（侧栏，文件浏览器样式）：
// 主蓝图（根）→ 组件；只有 module 是子树容器。
// 数据来自蓝图草稿——画布上添加组件后立即出现在树里。

export function BlueprintTree({ model, currentGraphId, onOpen }: {
  model: EfwModel;
  currentGraphId?: string;   // 蓝图当前打开的层级（高亮对应行）
  onOpen: (target: { graphId?: string; nodeId?: string }) => void;
}) {
  const components = model.components ?? [];
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const byParent = new Map<string | undefined, ComponentNode[]>();
  for (const c of components) {
    const p = c.parent ?? undefined;
    if (!byParent.has(p)) byParent.set(p, []);
    byParent.get(p)!.push(c);
  }
  const root = byParent.get(undefined) ?? [];

  const nodeMeta = (node: ComponentNode): string => {
    if (node.type === 'task.tick') return `${String(node.props?.period_ms ?? 10)} ms`;
    if (node.type === 'task.init') return '启动';
    const binding = COMPONENTS[node.type]?.function_binding;
    const fn = binding ? String(node.props?.[binding.property] ?? '') : '';
    return fn || '';
  };

  const rows = (parentId: string | undefined, depth: number): React.ReactNode =>
    (byParent.get(parentId) ?? []).map((c) => {
      const contract = COMPONENTS[c.type];
      const isModule = c.type === 'module';
      const isGroup = isModule;
      const isCollapsed = !!collapsed[c.id];
      const active = currentGraphId === c.id;
      const row = (
          <button className={`tree-row bp-tree-row${active ? ' active' : ''}`} style={{ paddingLeft: depth * 8 + 4 }}
            data-id={`bp-tree-node-${c.id}`}
             title={isModule ? '点击进入该模块子蓝图' : '在画布中选中'}
             onClick={() => onOpen(isModule ? { graphId: c.id } : { graphId: parentId, nodeId: c.id })}>
             {isGroup ? (
               <span className="twisty" aria-label={isCollapsed ? '展开' : '折叠'}
                 onClick={(e) => { e.stopPropagation(); setCollapsed((m) => ({ ...m, [c.id]: !m[c.id] })); }}>
                 {isCollapsed ? <ChevronRightIcon size={14} /> : <ChevronDownIcon size={14} />}
              </span>
            ) : (
              <span className="twisty empty" />
             )}
              <span className="glyph file"><span className="dot" style={{ background: CATEGORY_COLOR[categoryOf(c.type)] }} /></span>
              <span className="name">{c.label || contract?.label || c.type}</span>
               <span className="dir">{isModule ? '子蓝图' : nodeMeta(c)}</span>
            </button>
      );
      return (
        <div key={c.id}>
          {row}
          {isModule && !isCollapsed && rows(c.id, depth + 1)}
        </div>
      );
    });

  return (
    <div className="bp-tree" data-id="bp-tree">
      <div className="bp-tree-head">
        <DiagramIcon size={14} />
        <span>蓝图</span>
      </div>
      <button className={`tree-row bp-tree-root${currentGraphId === undefined ? ' active' : ''}`}
        data-id="bp-tree-root" onClick={() => onOpen({})}>
        <span className="twisty empty" />
        <span className="glyph file"><span className="dot" style={{ background: 'var(--bp-proc)' }} /></span>
        <span className="name">主蓝图</span>
        <span className="dir">{root.length} 组件</span>
      </button>
      {root.length ? rows(undefined, 1) : <div className="bp-tree-empty">（空）在画布左侧面板添加组件，会自动出现在这里</div>}
    </div>
  );
}
