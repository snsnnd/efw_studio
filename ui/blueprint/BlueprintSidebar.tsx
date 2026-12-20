import { useMemo, useState, type ReactNode } from 'react';
import { ChevronDownIcon, ChevronRightIcon } from '../components/icons';
import type { NodeTypeSpec } from '../registry/ComponentRegistry';
import { creationError } from '../registry/creationPolicy';
import { asComponents } from '../components/v2BlueprintController';
import type { V2ModelComponent } from '../types';

interface Props {
  model: Record<string, unknown>;
  graphId: string | undefined;
  types: readonly NodeTypeSpec[];
  onCreate: (type: string) => void;
  onNavigate: (id: string) => void;
  onEnterModule: (id: string) => void;
}

export function BlueprintSidebar({ model, graphId, types, onCreate, onNavigate, onEnterModule }: Props) {
  const [query, setQuery] = useState('');
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const search = query.trim().toLocaleLowerCase();
  const components = useMemo(() => asComponents(model), [model]);
  const moduleIds = useMemo(() => new Set(components.filter((node) => node.type === 'module').map((node) => node.id)), [components]);
  const typeById = useMemo(() => new Map(types.map((spec) => [spec.type, spec])), [types]);
  const categories = useMemo(() => {
    const grouped = new Map<string, NodeTypeSpec[]>();
    for (const spec of types) grouped.set(spec.category, [...(grouped.get(spec.category) ?? []), spec]);
    return [...grouped.entries()];
  }, [types]);
  const matches = (text: string) => !search || text.toLocaleLowerCase().includes(search);
  const label = (node: V2ModelComponent) => node.label ?? node.id;
  const nodeTitle = (node: V2ModelComponent) => [
    label(node),
    node.type,
    typeById.get(node.type)?.description,
  ].filter(Boolean).join('\n');
  const visited = new Set<string>();

  const toggleModule = (id: string) => setCollapsed((current) => {
    const next = new Set(current);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  });

  const renderNode = (node: V2ModelComponent, ancestors: Set<string> = new Set()): ReactNode => {
    if (ancestors.has(node.id)) return null;
    const path = new Set([...ancestors, node.id]);
    visited.add(node.id);
    const children = components.filter((item) => item.parent === node.id);
    const childRows = children.map((child) => renderNode(child, path)).filter(Boolean);
    const selfMatch = matches(`${label(node)} ${node.id} ${node.type}`);

    if (node.type === 'module') {
      const open = search ? true : !collapsed.has(node.id);
      if (!selfMatch && childRows.length === 0) return null;
      return (
        <div key={node.id} className="blueprint-tree-module" data-id={`v2-project-module-${node.id}`}>
          <div className="blueprint-tree-row">
            <button className="blueprint-tree-twisty" aria-expanded={open} aria-label={open ? '收起模块' : '展开模块'}
              onClick={() => toggleModule(node.id)}>
              {open ? <ChevronDownIcon size={12} /> : <ChevronRightIcon size={12} />}
            </button>
            <button className="blueprint-tree-node blueprint-tree-module-name" data-id={`v2-project-node-${node.id}`}
              aria-current={graphId === node.id ? 'page' : undefined} aria-expanded={open}
              title={`${nodeTitle(node)}\n点击${open ? '收起' : '展开'}模块`} onClick={() => toggleModule(node.id)}>
              <span>{label(node)}</span><small>{node.type}</small>
            </button>
            <button className="blueprint-tree-enter" data-id={`v2-enter-${node.id}`}
              title={`进入 ${label(node)}`} aria-label={`进入 ${label(node)}`} onClick={() => onEnterModule(node.id)}>
              进入
            </button>
          </div>
          {open && (
            <div className="blueprint-tree-branch">
              {childRows.length > 0
                ? childRows
                : <p className="blueprint-tree-empty">{search ? '模块内没有匹配项' : '模块内还没有组件'}</p>}
            </div>
          )}
        </div>
      );
    }

    if (!selfMatch) return null;
    return (
      <button key={node.id} className="blueprint-tree-node" data-id={`v2-project-node-${node.id}`}
        title={nodeTitle(node)} onClick={() => onNavigate(node.id)}>
        <span>{label(node)}</span><small>{node.type}</small>
      </button>
    );
  };

  const roots = components.filter((node) => !node.parent || !moduleIds.has(node.parent));
  const rows = roots.map((node) => renderNode(node));
  for (const node of components) if (!visited.has(node.id)) rows.push(renderNode(node));

  return (
    <div className="blueprint-sidebar" data-id="blueprint-sidebar">
      <div className="section-header">蓝图</div>
      <div className="blueprint-sidebar-search">
        <input className="input" aria-label="搜索组件与节点" data-id="v2-component-search"
          placeholder="搜索节点、组件或类型" value={query} onChange={(event) => setQuery(event.target.value)} />
      </div>
      <section aria-label="工程结构" className="blueprint-sidebar-section">
        <h3>工程结构</h3>
        <button className="blueprint-tree-root" data-id="v2-tree-root" aria-current={graphId ? undefined : 'page'}
          onClick={() => onEnterModule('')}>
          <span>主蓝图</span><small>root</small>
        </button>
        {rows}
        {components.length === 0 && <p className="empty-hint">从下方组件库开始添加。</p>}
        {components.length > 0 && rows.length === 0 && <p className="empty-hint">没有匹配的节点。</p>}
      </section>
      <section aria-label="组件库" className="blueprint-sidebar-section" data-id="v2-component-library">
        <h3>组件库</h3>
        <p className="blueprint-sidebar-hint">
          {graphId ? '添加到当前模块' : '主蓝图可添加模块与话题；执行组件需先进入模块'}
        </p>
        {categories.map(([category, specs]) => {
          const available = specs.filter((spec) => matches(`${spec.label} ${spec.type} ${category}`));
          if (available.length === 0) return null;
          return (
            <details key={category} open>
              <summary><span>{category}</span><small>{available.length}</small></summary>
              <div className="blueprint-tree-branch">
                {available.map((spec) => {
                  const error = creationError(spec, graphId);
                  return (
                    <button key={spec.type} className="blueprint-tree-node" disabled={!!error}
                      title={[
                        error ?? `新增 ${spec.label} · ${spec.type}`,
                        spec.description,
                      ].filter(Boolean).join('\n')} aria-label={`新增 ${spec.label}`}
                      data-id={`v2-add-${spec.type}`} onClick={() => onCreate(spec.type)}>
                      <span>{spec.label}</span><small>{spec.type}</small>
                    </button>
                  );
                })}
              </div>
            </details>
          );
        })}
        {search && categories.every(([, specs]) => !specs.some((spec) => matches(`${spec.label} ${spec.type} ${spec.category}`))) && (
          <p className="empty-hint">没有匹配的组件。</p>
        )}
      </section>
    </div>
  );
}
