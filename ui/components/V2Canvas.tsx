import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react';
import type { BlueprintController } from '../hooks/useV2Blueprint';
import type { NodeTypeSpec } from '../registry/ComponentRegistry';
import type {
  FunctionSymbol, V2Diagnostic, V2FunctionBinding, V2Link, V2ModelComponent, V2ResolvedNode,
} from '../types';
import {
  buildCanvasModel, portPosition, resolveCanvasTarget, uniqueLinkId,
  type CanvasFocusTarget, type CanvasNode, type CanvasPort,
} from './v2CanvasModel';
import { CanvasEdges } from '../canvas/CanvasEdges';
import { CanvasInspector } from '../canvas/CanvasInspector';
import { CanvasNodeCard } from '../canvas/CanvasNodeCard';
import { type BindingPhase } from '../canvas/BindingEditor';
import { useCanvasSelection } from '../canvas/useCanvasSelection';
import { useCanvasInteraction, type LinkDrop } from '../canvas/useCanvasInteraction';
import { edgePath } from '../canvas/canvasGeometry';
import {
  asComponents, moveNodes,
} from './v2BlueprintController';

// v2 画布：端口来自 resolved，坐标来自 layout.json；语义写回统一走 Service 的 blueprint.apply/save。

const GRID = 10;

interface Props {
  path: string;
  resolved: Record<string, unknown> | null | undefined;
  diagnostics: V2Diagnostic[];
  functions: FunctionSymbol[];
  files: string[];
  types: readonly NodeTypeSpec[];
  blueprint: BlueprintController;
  focusTarget?: CanvasFocusTarget | null;
  onFocusHandled: (token: number) => void;
  graphId: string | undefined;
  onGraphChange: (graphId: string | undefined) => void;
  onShowLibrary: () => void;
}

function componentOf(model: Record<string, unknown>, id: string): V2ModelComponent | undefined {
  return asComponents(model).find((item) => item.id === id);
}

export function V2Canvas({
  path, resolved, diagnostics, functions, files, types, blueprint, focusTarget, onFocusHandled, graphId, onGraphChange, onShowLibrary,
}: Props) {
  const [inspectorOpen, setInspectorOpen] = useState(() => window.innerWidth >= 1180);
  const [pendingLink, setPendingLink] = useState<{ node: string; port: string; channel: 'data' | 'event' } | null>(null);
  const handledFocusRef = useRef<number | null>(null);
  const { selection, clearSelection, selectNodes, toggleNode, selectLink } = useCanvasSelection();
  const {
    model: localModel, layout: localLayout, modelRef, layoutRef,
    message, flash, apply, applyOperations, setLayoutLive, commitLayout, undo, redo, canUndo, canRedo,
    checkConnection,
  } = blueprint;

  useEffect(() => {
    clearSelection();
  }, [clearSelection, graphId]);

  const canvas = useMemo(() => buildCanvasModel({
    model: localModel,
    resolved,
    layout: localLayout,
    graphId,
    diagnostics,
  }), [diagnostics, graphId, localLayout, localModel, resolved]);

  const nodeById = useMemo(() => new Map(canvas.nodes.map((node) => [node.id, node])), [canvas.nodes]);
  const typeById = useMemo(() => new Map(types.map((spec) => [spec.type, spec])), [types]);

  const handleLinkDrop = useCallback(async (drop: LinkDrop) => {
    try {
      const result = await checkConnection({
        path,
        model: drop.model,
        id: uniqueLinkId(drop.model),
        from_node: drop.fromNode,
        from_port: drop.fromPort,
        to_node: drop.toNode,
        to_port: drop.toPort,
        channel: drop.channel,
      });
      if (!result) return;
      if (modelRef.current !== drop.model) {
        flash('模型在连线校验期间已变化，请重新连线。');
        return;
      }
      if (!result.ok) {
        const first = result.diagnostics.find((item) => item.level === 'error') ?? result.diagnostics[0];
        flash(first ? `${first.code}：${first.message}` : '这条连线不合法');
        return;
      }
      void applyOperations([{ op: 'insert_link', link: result.link }]);
    } catch {
      flash('连线校验失败。');
    }
  }, [applyOperations, checkConnection, flash, modelRef, path]);

  useEffect(() => { setPendingLink(null); }, [graphId]);

  useEffect(() => {
    if (pendingLink && !nodeById.has(pendingLink.node)) setPendingLink(null);
  }, [nodeById, pendingLink]);

  useEffect(() => {
    if (!pendingLink) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      setPendingLink(null);
      flash('已取消连线。');
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [flash, pendingLink]);

  const handlePortDoubleClick = useCallback((
    event: ReactMouseEvent<SVGCircleElement>, node: CanvasNode, port: CanvasPort, direction: 'in' | 'out',
  ) => {
    event.preventDefault();
    event.stopPropagation();
    if (direction === 'out') {
      setPendingLink({ node: node.id, port: port.name, channel: port.channel });
      flash(`已选择 ${node.label}.${port.label}，双击目标输入端口完成连线；Esc 取消。`);
      return;
    }
    if (!pendingLink) {
      flash('先双击一个输出端口选择连线起点。');
      return;
    }
    if (pendingLink.node === node.id) {
      flash('不能连到同一个节点。');
      return;
    }
    if (pendingLink.channel !== port.channel) {
      flash(`通道不匹配：${pendingLink.channel} → ${port.channel}`);
      return;
    }
    const drop: LinkDrop = {
      model: modelRef.current,
      fromNode: pendingLink.node,
      fromPort: pendingLink.port,
      toNode: node.id,
      toPort: port.name,
      channel: pendingLink.channel,
    };
    setPendingLink(null);
    void handleLinkDrop(drop);
  }, [flash, handleLinkDrop, modelRef, pendingLink]);

  const {
    wrapRef, view, drag, startNodeDrag, startLinkDrag,
    onCanvasMouseDown, fitView, revealNodes, cancelViewSave,
  } = useCanvasInteraction({
    graphId,
    nodes: canvas.nodes,
    selection,
    layoutRef,
    modelRef,
    apply,
    setLayoutLive,
    commitLayout,
    flash,
    selectNodes,
    toggleNode,
    onLinkDrop: handleLinkDrop,
  });

  const handleCanvasMouseDown = useCallback((event: ReactMouseEvent<HTMLDivElement>) => {
    if (pendingLink) setPendingLink(null);
    onCanvasMouseDown(event);
  }, [onCanvasMouseDown, pendingLink]);

  const navigateGraph = useCallback((next: string | undefined) => {
    if (focusTarget) onFocusHandled(focusTarget.token);
    cancelViewSave();
    onGraphChange(next);
  }, [cancelViewSave, focusTarget, onFocusHandled, onGraphChange]);

  useEffect(() => {
    if (!focusTarget || handledFocusRef.current === focusTarget.token || drag?.mode === 'node') return;
    const target = resolveCanvasTarget(localModel, resolved, focusTarget);
    const acknowledge = () => {
      handledFocusRef.current = focusTarget.token;
      onFocusHandled(focusTarget.token);
    };
    if (!target) {
      acknowledge();
      flash('诊断目标已不存在，当前视图未改变。');
      return;
    }
    cancelViewSave();
    if (target.message && message !== target.message) {
      flash(target.message);
      return;
    }
    if (graphId !== target.graphId) {
      onGraphChange(target.graphId);
      return;
    }
    const reveal = () => {
      const nodes = target.nodeIds.flatMap((id) => {
        const node = nodeById.get(id);
        return node ? [node] : [];
      });
      if (nodes.length !== target.nodeIds.length || !revealNodes(nodes)) return false;
      const element = wrapRef.current?.querySelector<SVGElement>(`[data-id="${CSS.escape(`v2-${target.kind === 'node' ? 'node' : 'edge'}-${target.id}`)}"]`);
      if (target.kind === 'node') selectNodes([target.id]);
      else selectLink(target.id);
      wrapRef.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      (element ?? wrapRef.current)?.focus({ preventScroll: true });
      acknowledge();
      return true;
    };
    if (reveal()) return;
    const observer = new ResizeObserver(() => { if (reveal()) observer.disconnect(); });
    if (wrapRef.current) observer.observe(wrapRef.current);
    return () => observer.disconnect();
  }, [cancelViewSave, drag?.mode, flash, focusTarget, graphId, localModel, message, nodeById, onFocusHandled, onGraphChange, resolved, revealNodes, selectLink, selectNodes, wrapRef]);

  // ---- 删除连线 / 节点 ----
  const removeLink = useCallback((id: string) => {
    void applyOperations([{ op: 'remove_link', id }]).then((saved) => {
      if (saved) clearSelection();
    });
  }, [applyOperations, clearSelection]);

  const removeSelectedNodes = useCallback(() => {
    if (selection.nodes.length === 0) return;
    const deletingModule = selection.nodes.some((id) => componentOf(modelRef.current, id)?.type === 'module');
    if (deletingModule && !window.confirm('删除模块会同时删除其内部节点与相关连线，继续吗？')) return;
    void applyOperations([{ op: 'remove_component', ids: selection.nodes }]).then((saved) => {
      if (!saved) return;
      selectNodes([]);
      if (saved.removed.length > 1) flash(`已删除 ${saved.removed.length} 个节点。`);
    });
  }, [applyOperations, flash, modelRef, selectNodes, selection.nodes]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const active = document.activeElement;
      if (!active || !wrapRef.current?.closest('[data-id="v2-canvas-root"]')?.contains(active)) return;
      if (['INPUT', 'SELECT', 'TEXTAREA'].includes(active.tagName) || active.getAttribute('contenteditable') === 'true') return;
      const mod = event.ctrlKey || event.metaKey;
      if (mod && event.key.toLowerCase() === 'z') {
        event.preventDefault();
        if (event.shiftKey) redo();
        else undo();
        return;
      }
      if (mod && event.key.toLowerCase() === 'y') {
        event.preventDefault();
        redo();
        return;
      }
      if (event.key !== 'Delete' && event.key !== 'Backspace') return;
      event.preventDefault();
      if (selection.link) removeLink(selection.link);
      else removeSelectedNodes();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [redo, removeLink, removeSelectedNodes, selection, undo, wrapRef]);

  // ---- 模型补丁 ----
  const setLabel = useCallback((id: string, label: string | undefined) => {
    void applyOperations([{ op: 'set_label', id, label: label ?? null }]);
  }, [applyOperations]);

  const setProp = useCallback((id: string, name: string, value?: number | string | boolean) => {
    void applyOperations([{
      op: 'set_property', id, key: name,
      ...(value === undefined ? { delete: true } : { value }),
    }]);
  }, [applyOperations]);

  const setBinding = useCallback((id: string, phase: BindingPhase, binding: V2FunctionBinding | null) => {
    void applyOperations([binding
      ? { op: 'set_binding', id, name: phase, binding }
      : { op: 'set_binding', id, name: phase, clear: true }]);
  }, [applyOperations]);

  const moveSelectedNode = useCallback((id: string, dx: number, dy: number) => {
    const ids = selection.nodes.includes(id) ? selection.nodes : [id];
    const positions: Record<string, { x: number; y: number }> = {};
    for (const nodeId of ids) {
      const node = nodeById.get(nodeId);
      const point = layoutRef.current.nodes[nodeId] ?? (node ? { x: node.x, y: node.y } : undefined);
      if (point) positions[nodeId] = { x: point.x + dx, y: point.y + dy };
    }
    if (Object.keys(positions).length === 0) return;
    apply({ model: modelRef.current, layout: moveNodes(layoutRef.current, positions) });
  }, [apply, layoutRef, modelRef, nodeById, selection.nodes]);



  // ---- 渲染数据 ----
  const selectedNode = selection.nodes.length === 1 ? nodeById.get(selection.nodes[0]) : undefined;
  const selectedComponent = selectedNode ? componentOf(localModel, selectedNode.id) : undefined;
  const selectedType = selectedComponent ? typeById.get(selectedComponent.type) : undefined;
  const resolvedNode = useMemo(() => {
    if (!selectedNode) return undefined;
    const nodes = Array.isArray(resolved?.nodes) ? resolved.nodes as V2ResolvedNode[] : [];
    return nodes.find((node) => node.id === selectedNode.id);
  }, [resolved, selectedNode]);
  const selectedLink = selection.link ? canvas.links.find((link) => link.id === selection.link) : undefined;

  const edges = useMemo(() => canvas.links.map((link) => {
    const source = nodeById.get(link.from.node);
    const target = nodeById.get(link.to.node);
    if (!source || !target) return null;
    const outputIndex = source.outputs.findIndex((port) => port.name === link.from.port);
    const inputIndex = target.inputs.findIndex((port) => port.name === link.to.port);
    if (outputIndex < 0 || inputIndex < 0) return null;
    const a = portPosition(source, 'out', outputIndex);
    const b = portPosition(target, 'in', inputIndex);
    return { link, d: edgePath(a.x, a.y, b.x, b.y) };
  }).filter(Boolean) as { link: (typeof canvas.links)[number]; d: string }[], [canvas.links, edgePath, nodeById]);

  const tempEdge = drag?.mode === 'link'
    ? (() => {
      const source = nodeById.get(drag.from.split('.')[0]);
      if (!source) return null;
      const index = source.outputs.findIndex((port) => port.name === drag.from.split('.')[1]);
      if (index < 0) return null;
      const a = portPosition(source, 'out', index);
      return { d: edgePath(a.x, a.y, drag.x, drag.y), channel: drag.channel };
    })()
    : null;

  const graphTitle = graphId
    ? (canvas.modules.find((module) => module.id === graphId)?.label ?? graphId)
    : '主蓝图';

  return (
    <div className={`bp-arch v2-canvas${inspectorOpen ? ' inspector-open' : ''}`} data-id="v2-canvas-root">
      <div className="bp-canvas-wrap">
        <div className="v2-canvas-bar">
          <div className="bp-crumbs">
            <button className={`bp-crumb ${graphId ? '' : 'active'}`} disabled={!graphId} onClick={() => navigateGraph(undefined)}>主蓝图</button>
            {graphId && (
              <>
                <span className="bp-crumb-sep">›</span>
                <span className="bp-crumb active">{graphTitle}</span>
              </>
            )}
          </div>
          <div className="v2-add-group">
            <button className="btn" data-id="v2-open-library" onClick={onShowLibrary}>组件库</button>
            <button className="btn" data-id="v2-undo" disabled={!canUndo} onClick={undo} title="撤销 Ctrl+Z">撤销</button>
            <button className="btn" data-id="v2-redo" disabled={!canRedo} onClick={redo} title="重做 Ctrl+Shift+Z">重做</button>
          </div>
          <button className="btn" data-id="v2-fit" onClick={fitView}>适配视图</button>
          <button className="btn" data-id="v2-toggle-inspector" aria-expanded={inspectorOpen}
            onClick={() => setInspectorOpen((open) => !open)}>检查器</button>
        </div>
        <div
          ref={wrapRef}
          className="bp-canvas"
          data-id="v2-canvas"
          tabIndex={-1}
          aria-label="蓝图画布"
          onMouseDown={handleCanvasMouseDown}
        >
          <div className="bp-canvas-guide">
            <strong>{graphId ? '模块内部执行链' : '系统级模块关系'}</strong>
            <span>实线 = 数据 · 虚线 = 事件 · 双击模块进入</span>
          </div>
          {pendingLink && (
            <div className="bp-link-pending" data-id="v2-link-pending">
              从 {pendingLink.node}.{pendingLink.port} 连线：双击目标输入端口完成；Esc 取消
            </div>
          )}
          <svg className="bp-svg">
            <defs>
              <pattern id="v2-grid-pat" width={GRID * 2} height={GRID * 2} patternUnits="userSpaceOnUse">
                <circle cx={1} cy={1} r={1} className="bp-grid-dot" />
              </pattern>
            </defs>
            <g transform={`translate(${view.tx} ${view.ty}) scale(${view.scale})`}>
              <rect className="bp-grid" x={-20000} y={-20000} width={40000} height={40000} fill="url(#v2-grid-pat)" />
              <CanvasEdges
                edges={edges}
                selectedLink={selection.link}
                onSelect={selectLink}
              />
              {tempEdge && <path className={`bp-edge-temp is-${tempEdge.channel}`} d={tempEdge.d} />}
              {canvas.nodes.map((node) => (
                <CanvasNodeCard
                  key={node.id}
                  node={node}
                  selected={selection.nodes.includes(node.id)}
                  onMouseDown={startNodeDrag}
                  onDoubleClick={() => {
                    if (node.type === 'module') navigateGraph(node.id);
                  }}
                  onStartLink={startLinkDrag}
                  onPortDoubleClick={handlePortDoubleClick}
                  pendingPort={pendingLink?.node === node.id ? pendingLink.port : undefined}
                  onActivate={() => selectNodes([node.id])}
                  onMove={(dx, dy) => moveSelectedNode(node.id, dx, dy)}
                />
              ))}
            </g>
          </svg>
          {canvas.nodes.length === 0 && (
            <div className="bp-empty-canvas">
              <strong>{graphId ? '模块子蓝图为空' : '主蓝图为空'}</strong>
              <span>从上方选择类型并点击“新增节点”开始编辑；属性与绑定在右侧检查器完成。</span>
            </div>
          )}
          <p className="bp-canvas-hint">滚轮平移 · Ctrl/⌘+滚轮缩放 · Space/中键拖动平移 · 拖端口或双击输出后双击输入连线 · Delete 删除 · Ctrl+Z 撤销</p>
        </div>
      </div>

      <aside className="bp-props" aria-label="检查器" data-id="v2-inspector" hidden={!inspectorOpen}>
        {selectedNode && selectedComponent ? (
          <CanvasInspector
            node={selectedNode}
            component={selectedComponent}
            typeSpec={selectedType}
            resolvedNode={resolvedNode}
            functions={functions}
            files={files}
            path={path}
            moduleSourceDir={sourceDirOf(localModel, selectedComponent)}
            onDelete={removeSelectedNodes}
            onLabelChange={setLabel}
            onPropChange={setProp}
            onBindingChange={setBinding}
          />
        ) : selection.nodes.length > 1 ? (
          <>
            <div className="bp-props-head"><b>已选择 {selection.nodes.length} 个节点</b></div>
            <p className="bp-note">{selection.nodes.join('、')}</p>
            <p className="bp-note">拖动任一选中节点会一起移动；Delete 删除，Ctrl+Z 撤销。</p>
            <button className="bp-add" data-id="v2-del-nodes" onClick={removeSelectedNodes}>删除选中节点</button>
          </>
        ) : selectedLink ? (
          <>
            <div className="bp-props-head"><b>连线</b></div>
            <p className="bp-note">{selectedLink.from.node}.{selectedLink.from.port} → {selectedLink.to.node}.{selectedLink.to.port}</p>
            <p className="bp-note">通道 {selectedLink.channel}{selectedLink.read ? ` · 读取 ${selectedLink.read}` : ''}</p>
            <button className="bp-add" data-id="v2-del-link" onClick={() => removeLink(selectedLink.id)}>删除连线</button>
          </>
        ) : (
          <p className="bp-note">点击节点查看端口与绑定；点击连线可删除。拖动节点会自动保存布局。</p>
        )}
      </aside>
    </div>
  );
}

function sourceDirOf(model: Record<string, unknown>, component: V2ModelComponent): string {
  const parentId = component.parent;
  if (!parentId) return '';
  const parent = asComponents(model).find((item) => item.id === parentId);
  return parent?.source_dir || `src/${parentId}`;
}
