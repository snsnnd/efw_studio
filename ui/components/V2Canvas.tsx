import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react';
import { call, RpcError } from '../rpc';
import type {
  BlueprintLayout, BlueprintSaveResult, FunctionSymbol, V2ArgumentSource, V2BindingArg, V2Diagnostic,
  V2FnReturns, V2FunctionBinding, V2Link, V2LinkCheck, V2ModelComponent, V2ResolvedNode, V2ResolvedPort,
  V2Check,
} from '../types';
import {
  NODE_HEAD, NODE_ROW, NODE_W, buildCanvasModel, contentBounds, nodeHeight, portPosition,
  uniqueLinkId, withNodePosition, withView, type CanvasNode, type CanvasPort, type CanvasView,
} from './v2CanvasModel';

// v2 画布：端口来自 resolved，坐标来自 layout.json；语义写回统一走 blueprint.save。

const GRID = 10;
const PHASES = ['init', 'run', 'stop'] as const;
type Phase = typeof PHASES[number];

export interface V2CanvasSaved {
  model: Record<string, unknown>;
  layout: BlueprintLayout;
  modelRevision: string;
  layoutRevision: string;
  analysis: V2Check | null;
}

interface Props {
  path: string;
  model: Record<string, unknown>;
  layout: BlueprintLayout;
  modelRevision: string;
  layoutRevision: string;
  resolved: Record<string, unknown> | null | undefined;
  diagnostics: V2Diagnostic[];
  functions: FunctionSymbol[];
  onSaved: (next: V2CanvasSaved) => void;
}

type Drag =
  | { mode: 'node'; id: string; dx: number; dy: number; moved: boolean }
  | { mode: 'pan'; sx: number; sy: number; tx: number; ty: number; moved: boolean }
  | { mode: 'link'; from: string; channel: 'data' | 'event'; x: number; y: number }
  | null;

function newOperationId(): string {
  const crypto = globalThis.crypto as Crypto | undefined;
  if (crypto?.randomUUID) return crypto.randomUUID();
  return `save-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function asComponents(model: Record<string, unknown>): V2ModelComponent[] {
  return Array.isArray(model.components) ? model.components as V2ModelComponent[] : [];
}

function componentOf(model: Record<string, unknown>, id: string): V2ModelComponent | undefined {
  return asComponents(model).find((item) => item.id === id);
}

function dataPorts(ports: V2ResolvedPort[] | undefined): V2ResolvedPort[] {
  return (ports ?? []).filter((port) => port.channel === 'data');
}

export function V2Canvas({
  path, model, layout, modelRevision, layoutRevision, resolved, diagnostics, functions, onSaved,
}: Props) {
  const [graphId, setGraphId] = useState<string | undefined>(undefined);
  const [selection, setSelection] = useState<{ kind: 'node'; id: string } | { kind: 'link'; id: string } | null>(null);
  const [localModel, setLocalModel] = useState(model);
  const [localLayout, setLocalLayout] = useState(layout);
  const [view, setView] = useState<CanvasView>({ tx: 40, ty: 20, scale: 1 });
  const [drag, setDrag] = useState<Drag>(null);
  const [message, setMessage] = useState('');
  const [saving, setSaving] = useState(false);

  const wrapRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<Drag>(null);
  dragRef.current = drag;
  const modelRef = useRef(localModel);
  const layoutRef = useRef(localLayout);
  const viewRef = useRef(view);
  const modelRevRef = useRef(modelRevision);
  const layoutRevRef = useRef(layoutRevision);
  const savingRef = useRef(false);
  const pendingRef = useRef<{ model: Record<string, unknown>; layout: BlueprintLayout } | null>(null);
  const viewTimerRef = useRef<number | null>(null);
  modelRef.current = localModel;
  layoutRef.current = localLayout;
  viewRef.current = view;

  useEffect(() => {
    if (modelRevRef.current === modelRevision) return;
    modelRevRef.current = modelRevision;
    setLocalModel(model);
  }, [modelRevision, model]);

  useEffect(() => {
    if (layoutRevRef.current === layoutRevision) return;
    layoutRevRef.current = layoutRevision;
    setLocalLayout(layout);
  }, [layoutRevision, layout]);

  useEffect(() => {
    setView(graphId ? (layoutRef.current.views[graphId] ?? { tx: 40, ty: 20, scale: 1 }) : { tx: 40, ty: 20, scale: 1 });
    setSelection(null);
  }, [graphId]);

  const flash = useCallback((text: string) => {
    setMessage(text);
    window.setTimeout(() => setMessage((current) => (current === text ? '' : current)), 3200);
  }, []);

  const updateModel = useCallback((next: Record<string, unknown>) => {
    modelRef.current = next;
    setLocalModel(next);
  }, []);

  const updateLayout = useCallback((next: BlueprintLayout) => {
    // 同步写 ref：鼠标移动是连续的，不能等 React 提交后才读到新坐标。
    layoutRef.current = next;
    setLocalLayout(next);
  }, []);

  const persist = useCallback(async (nextModel: Record<string, unknown>, nextLayout: BlueprintLayout) => {
    if (savingRef.current) {
      pendingRef.current = { model: nextModel, layout: nextLayout };
      return;
    }
    savingRef.current = true;
    setSaving(true);
    try {
      const result = await call<BlueprintSaveResult>('blueprint.save', {
        path,
        operation_id: newOperationId(),
        model: nextModel,
        layout: nextLayout,
        revisions: { model: modelRevRef.current, layout: layoutRevRef.current },
      });
      modelRevRef.current = result.revisions['efw.json'] ?? modelRevRef.current;
      layoutRevRef.current = result.revisions['layout.json'] ?? layoutRevRef.current;
      modelRef.current = nextModel;
      layoutRef.current = nextLayout;
      setLocalModel(nextModel);
      setLocalLayout(nextLayout);
      onSaved({
        model: nextModel,
        layout: nextLayout,
        modelRevision: modelRevRef.current,
        layoutRevision: layoutRevRef.current,
        analysis: result.analysis,
      });
      if (result.analysis && !result.analysis.ok) flash('已保存；检查发现错误，请在下方诊断中查看。');
      else if (result.analysis_error) flash(`已保存；分析失败：${result.analysis_error.message}`);
    } catch (error) {
      flash(`保存失败：${(error as RpcError).message ?? String(error)}`);
    } finally {
      savingRef.current = false;
      setSaving(false);
      const pending = pendingRef.current;
      pendingRef.current = null;
      if (pending) void persist(pending.model, pending.layout);
    }
  }, [flash, onSaved, path]);

  const canvas = useMemo(() => buildCanvasModel({
    model: localModel,
    resolved,
    layout: localLayout,
    graphId,
    diagnostics,
  }), [diagnostics, graphId, localLayout, localModel, resolved]);

  const nodeById = useMemo(() => new Map(canvas.nodes.map((node) => [node.id, node])), [canvas.nodes]);

  // ---- 坐标换算 ----
  const worldPoint = useCallback((clientX: number, clientY: number) => {
    const rect = wrapRef.current?.getBoundingClientRect();
    if (!rect) return { x: 0, y: 0 };
    return {
      x: (clientX - rect.left - view.tx) / view.scale,
      y: (clientY - rect.top - view.ty) / view.scale,
    };
  }, [view]);

  // ---- 保存视图（仅模块层；主蓝图层视图不写 layout）----
  const scheduleViewSave = useCallback(() => {
    if (!graphId) return;
    if (viewTimerRef.current !== null) window.clearTimeout(viewTimerRef.current);
    viewTimerRef.current = window.setTimeout(() => {
      viewTimerRef.current = null;
      const next = withView(layoutRef.current, graphId, viewRef.current);
      updateLayout(next);
      void persist(modelRef.current, next);
    }, 600);
  }, [graphId, persist, updateLayout]);

  // ---- 节点拖动 ----
  const startNodeDrag = useCallback((event: ReactMouseEvent<SVGGElement>, node: CanvasNode) => {
    if (saving) { flash('正在保存，请稍后再拖动'); return; }
    event.stopPropagation();
    setSelection({ kind: 'node', id: node.id });
    const point = worldPoint(event.clientX, event.clientY);
    setDrag({ mode: 'node', id: node.id, dx: point.x - node.x, dy: point.y - node.y, moved: false });
  }, [flash, saving, worldPoint]);

  const startLinkDrag = useCallback((event: ReactMouseEvent<SVGCircleElement>, node: CanvasNode, port: CanvasPort) => {
    if (saving) { flash('正在保存，请稍后再连线'); return; }
    event.stopPropagation();
    const point = worldPoint(event.clientX, event.clientY);
    const next: Drag = { mode: 'link', from: `${node.id}.${port.name}`, channel: port.channel, x: point.x, y: point.y };
    dragRef.current = next;
    setDrag(next);
  }, [flash, saving, worldPoint]);

  // ---- 全局指针 ----
  useEffect(() => {
    if (!drag) return;
    const onMove = (event: MouseEvent) => {
      const current = dragRef.current;
      if (!current) return;
      const rect = wrapRef.current?.getBoundingClientRect();
      if (!rect) return;
      if (current.mode === 'node') {
        const point = {
          x: (event.clientX - rect.left - view.tx) / view.scale - current.dx,
          y: (event.clientY - rect.top - view.ty) / view.scale - current.dy,
        };
        const snapped = { x: Math.round(point.x / GRID) * GRID, y: Math.round(point.y / GRID) * GRID };
        updateLayout(withNodePosition(layoutRef.current, current.id, snapped.x, snapped.y));
        dragRef.current = { ...current, moved: true };
        setDrag(dragRef.current);
      } else if (current.mode === 'pan') {
        setView({
          ...viewRef.current,
          tx: current.tx + (event.clientX - current.sx),
          ty: current.ty + (event.clientY - current.sy),
        });
        dragRef.current = { ...current, moved: true };
        setDrag(dragRef.current);
      } else {
        const next = {
          ...current,
          x: (event.clientX - rect.left - view.tx) / view.scale,
          y: (event.clientY - rect.top - view.ty) / view.scale,
        };
        dragRef.current = next;
        setDrag(next);
      }
    };

    const onUp = (event: MouseEvent) => {
      const current = dragRef.current;
      dragRef.current = null;
      setDrag(null);
      if (!current) return;
      if (current.mode === 'node') {
        if (current.moved) void persist(modelRef.current, layoutRef.current);
        return;
      }
      if (current.mode === 'pan') {
        if (current.moved) scheduleViewSave();
        return;
      }
      const target = (event.target as Element | null)?.closest?.('[data-v2-port]') as HTMLElement | null;
      const spec = target?.dataset.v2Port;
      if (!spec) { flash('连线必须落在输入端口上'); return; }
      const [side, nodeId, port, channel] = spec.split('|');
      if (side !== 'in') { flash('连线必须从输出端口接到输入端口'); return; }
      if (channel !== current.channel) { flash(`通道不匹配：${current.channel} → ${channel}`); return; }
      const [fromNode, fromPort] = current.from.split('.');
      if (`${nodeId}.${port}` === current.from) { flash('不能连到自己'); return; }
      void (async () => {
        try {
          const result = await call<V2LinkCheck>('blueprint.connection.check', {
            path,
            model: modelRef.current,
            id: uniqueLinkId(modelRef.current),
            from_node: fromNode,
            from_port: fromPort,
            to_node: nodeId,
            to_port: port,
            channel: current.channel,
          });
          if (!result.ok) {
            const first = result.diagnostics.find((item) => item.level === 'error') ?? result.diagnostics[0];
            flash(first ? `${first.code}：${first.message}` : '这条连线不合法');
            return;
          }
          const links = Array.isArray(modelRef.current.links) ? modelRef.current.links as V2Link[] : [];
          const nextModel = { ...modelRef.current, links: [...links, result.link] };
          updateModel(nextModel);
          await persist(nextModel, layoutRef.current);
        } catch (error) {
          flash(`连线校验失败：${(error as RpcError).message ?? String(error)}`);
        }
      })();
    };

    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    return () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
  }, [drag, flash, path, persist, scheduleViewSave, updateLayout, updateModel, view]);

  // ---- 删除连线 ----
  const removeLink = useCallback((id: string) => {
    const links = Array.isArray(modelRef.current.links) ? modelRef.current.links as V2Link[] : [];
    const nextModel = { ...modelRef.current, links: links.filter((link) => link.id !== id) };
    updateModel(nextModel);
    setSelection(null);
    void persist(nextModel, layoutRef.current);
  }, [persist, updateModel]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Delete' && event.key !== 'Backspace') return;
      const active = document.activeElement;
      if (active && ['INPUT', 'SELECT', 'TEXTAREA'].includes(active.tagName)) return;
      if (selection?.kind === 'link') removeLink(selection.id);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [removeLink, selection]);

  const onWheel = useCallback((event: React.WheelEvent) => {
    event.preventDefault();
    const rect = wrapRef.current?.getBoundingClientRect();
    if (!rect) return;
    const cx = event.clientX - rect.left;
    const cy = event.clientY - rect.top;
    setView((current) => {
      const scale = Math.min(2.5, Math.max(0.4, current.scale * (event.deltaY < 0 ? 1.12 : 0.9)));
      return {
        scale,
        tx: cx - ((cx - current.tx) / current.scale) * scale,
        ty: cy - ((cy - current.ty) / current.scale) * scale,
      };
    });
    scheduleViewSave();
  }, [scheduleViewSave]);

  const fitView = useCallback(() => {
    const rect = wrapRef.current?.getBoundingClientRect();
    if (!rect || canvas.nodes.length === 0) return;
    const bounds = contentBounds(canvas.nodes);
    const margin = 30;
    const scale = Math.min(
      2.5,
      Math.max(0.4, Math.min(
        (rect.width - margin * 2) / Math.max(1, bounds.maxX - bounds.minX),
        (rect.height - margin * 2) / Math.max(1, bounds.maxY - bounds.minY),
      )),
    );
    setView({
      scale,
      tx: rect.width / 2 - ((bounds.minX + bounds.maxX) / 2) * scale,
      ty: rect.height / 2 - ((bounds.minY + bounds.maxY) / 2) * scale,
    });
    scheduleViewSave();
  }, [canvas.nodes, scheduleViewSave]);

  // ---- 模型补丁 ----
  const patchComponent = useCallback((id: string, mutate: (component: V2ModelComponent) => V2ModelComponent) => {
    const nextComponents = asComponents(modelRef.current).map((component) => (
      component.id === id ? mutate(component) : component
    ));
    const nextModel = { ...modelRef.current, components: nextComponents };
    updateModel(nextModel);
    void persist(nextModel, layoutRef.current);
  }, [persist, updateModel]);

  const setProp = useCallback((id: string, name: string, value?: number | string | boolean) => {
    patchComponent(id, (component) => {
      const props = { ...(component.props ?? {}) };
      if (value === undefined) delete props[name];
      else props[name] = value;
      return { ...component, props };
    });
  }, [patchComponent]);

  const setBinding = useCallback((id: string, phase: Phase, binding: V2FunctionBinding | null) => {
    patchComponent(id, (component) => {
      const bindings = { ...(component.bindings ?? {}) };
      if (binding) bindings[phase] = binding;
      else delete bindings[phase];
      // 空 bindings 不符合 v2 schema（run 必填），移除整个字段。
      if (Object.keys(bindings).length === 0) {
        const next = { ...component };
        delete next.bindings;
        return next;
      }
      return { ...component, bindings };
    });
  }, [patchComponent]);

  // ---- 渲染数据 ----
  const selectedNode = selection?.kind === 'node' ? nodeById.get(selection.id) : undefined;
  const selectedComponent = selectedNode ? componentOf(localModel, selectedNode.id) : undefined;
  const resolvedNode = useMemo(() => {
    if (!selectedNode) return undefined;
    const nodes = Array.isArray(resolved?.nodes) ? resolved.nodes as V2ResolvedNode[] : [];
    return nodes.find((node) => node.id === selectedNode.id);
  }, [resolved, selectedNode]);
  const selectedLink = selection?.kind === 'link' ? canvas.links.find((link) => link.id === selection.id) : undefined;

  const edgePath = useCallback((x1: number, y1: number, x2: number, y2: number) => {
    const dx = Math.max(40, Math.abs(x2 - x1) * 0.4);
    return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
  }, []);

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
    <div className="bp-arch v2-canvas" data-id="v2-canvas-root">
      <div className="bp-canvas-wrap">
        <div className="v2-canvas-bar">
          <div className="bp-crumbs">
            <button className={`bp-crumb ${graphId ? '' : 'active'}`} disabled={!graphId} onClick={() => setGraphId(undefined)}>主蓝图</button>
            {graphId && (
              <>
                <span className="bp-crumb-sep">›</span>
                <span className="bp-crumb active">{graphTitle}</span>
              </>
            )}
          </div>
          <span className="v2-canvas-state" data-id="v2-save-state">
            {saving ? '保存中…' : `错误 ${canvas.errorCount} · 警告 ${canvas.warnCount}`}
          </span>
          <button className="btn" data-id="v2-fit" disabled={saving} onClick={fitView}>适配视图</button>
        </div>
        {message && <p className="bp-flash" role="alert" data-id="v2-canvas-message">{message}</p>}
        <div
          ref={wrapRef}
          className="bp-canvas"
          data-id="v2-canvas"
          onMouseDown={(event) => {
            const target = event.target as Element;
            if (target === event.currentTarget || target.tagName === 'svg' || target.classList.contains('bp-grid')) {
              setSelection(null);
              setDrag({ mode: 'pan', sx: event.clientX, sy: event.clientY, tx: view.tx, ty: view.ty, moved: false });
            }
          }}
          onWheel={onWheel}
        >
          <div className="bp-canvas-guide">
            <strong>{graphId ? '模块内部执行链' : '系统级模块关系'}</strong>
            <span>实线 = 数据 · 虚线 = 事件 · 双击模块进入</span>
          </div>
          <svg className="bp-svg">
            <defs>
              <pattern id="v2-grid-pat" width={GRID * 2} height={GRID * 2} patternUnits="userSpaceOnUse">
                <circle cx={1} cy={1} r={1} className="bp-grid-dot" />
              </pattern>
            </defs>
            <g transform={`translate(${view.tx} ${view.ty}) scale(${view.scale})`}>
              <rect className="bp-grid" x={-20000} y={-20000} width={40000} height={40000} fill="url(#v2-grid-pat)" />
              {edges.map(({ link, d }) => (
                <g
                  key={link.id}
                  className={`bp-edge is-${link.channel}${selection?.kind === 'link' && selection.id === link.id ? ' is-selected' : ''}`}
                  data-id={`v2-edge-${link.id}`}
                  onClick={() => setSelection({ kind: 'link', id: link.id })}
                >
                  <title>{`${link.from.node}.${link.from.port} → ${link.to.node}.${link.to.port}`}</title>
                  <path className="bp-edge-hit" d={d} />
                  <path className="bp-edge-line" d={d} />
                  {link.channel === 'data' && <path className="bp-edge-flow" d={d} />}
                </g>
              ))}
              {tempEdge && <path className={`bp-edge-temp is-${tempEdge.channel}`} d={tempEdge.d} />}
              {canvas.nodes.map((node) => (
                <CanvasNodeCard
                  key={node.id}
                  node={node}
                  selected={selection?.kind === 'node' && selection.id === node.id}
                  onMouseDown={startNodeDrag}
                  onDoubleClick={() => {
                    if (node.type === 'module') setGraphId(node.id);
                  }}
                  onStartLink={startLinkDrag}
                />
              ))}
            </g>
          </svg>
          {canvas.nodes.length === 0 && (
            <div className="bp-empty-canvas">
              <strong>{graphId ? '模块子蓝图为空' : '主蓝图为空'}</strong>
              <span>B2 暂不提供节点新增；请在 efw.json 中补充组件。</span>
            </div>
          )}
          <p className="bp-canvas-hint">拖节点移动（自动保存布局）· 拖端口连线 · Delete 删除选中连线</p>
        </div>
      </div>

      <aside className="bp-props" aria-label="检查器">
        {selectedNode && selectedComponent ? (
          <>
            <div className="bp-props-head">
              <b>{selectedNode.label}</b>
              <span className="bp-note">{selectedNode.type}</span>
            </div>
            <label className="bp-field"><span>组件 ID</span>
              <input className="bp-input id" value={selectedNode.id} readOnly aria-label="组件 ID" />
            </label>
            <div className="v2-inspector-meta">
              {selectedNode.parent && <span>parent {selectedNode.parent}</span>}
              {selectedNode.taskId && <span>task {selectedNode.taskId}</span>}
              {selectedNode.bindingStatus && <span>binding {selectedNode.bindingStatus}</span>}
              {selectedNode.errorCount > 0 && <span className="is-error">错误 {selectedNode.errorCount}</span>}
            </div>

            <PortTable node={selectedNode} />

            {Object.keys(selectedComponent.props ?? {}).length > 0 && (
              <div className="v2-inspector-section">
                <b>属性</b>
                {Object.entries(selectedComponent.props ?? {}).map(([name, value]) => (
                  <label key={name} className="bp-field">
                    <span>{name}</span>
                    {typeof value === 'boolean' ? (
                      <input
                        type="checkbox"
                        checked={value}
                        disabled={saving}
                        aria-label={name}
                        onChange={(event) => setProp(selectedNode.id, name, event.target.checked)}
                      />
                    ) : (
                      <input
                        key={`${name}-${String(value)}`}
                        className={`bp-input${typeof value === 'number' ? ' num' : ''}`}
                        type={typeof value === 'number' ? 'number' : 'text'}
                        defaultValue={String(value)}
                        disabled={saving}
                        aria-label={name}
                        onBlur={(event) => {
                          const raw = event.target.value;
                          const parsed = typeof value === 'number' ? Number(raw) : raw;
                          if (parsed === value || (typeof parsed === 'number' && !Number.isFinite(parsed))) return;
                          setProp(selectedNode.id, name, parsed);
                        }}
                      />
                    )}
                  </label>
                ))}
              </div>
            )}

            <BindingEditor
              component={selectedComponent}
              resolvedNode={resolvedNode}
              functions={functions}
              moduleSourceDir={sourceDirOf(localModel, selectedComponent)}
              saving={saving}
              onChange={setBinding}
            />

            <p className="bp-note">布局坐标与视图走 layout.json；属性、连线、绑定走 efw.json。</p>
          </>
        ) : selectedLink ? (
          <>
            <div className="bp-props-head"><b>连线</b></div>
            <p className="bp-note">{selectedLink.from.node}.{selectedLink.from.port} → {selectedLink.to.node}.{selectedLink.to.port}</p>
            <p className="bp-note">通道 {selectedLink.channel}{selectedLink.read ? ` · 读取 ${selectedLink.read}` : ''}</p>
            <button className="bp-add" data-id="v2-del-link" disabled={saving} onClick={() => removeLink(selectedLink.id)}>删除连线</button>
          </>
        ) : (
          <p className="bp-note">点击节点查看端口与绑定；点击连线可删除。拖动节点会自动保存布局。</p>
        )}
      </aside>
    </div>
  );
}

function CanvasNodeCard({ node, selected, onMouseDown, onDoubleClick, onStartLink }: {
  node: CanvasNode;
  selected: boolean;
  onMouseDown: (event: ReactMouseEvent<SVGGElement>, node: CanvasNode) => void;
  onDoubleClick: () => void;
  onStartLink: (event: ReactMouseEvent<SVGCircleElement>, node: CanvasNode, port: CanvasPort) => void;
}) {
  const height = nodeHeight(node);
  const rows = Math.max(node.inputs.length, node.outputs.length, 1);
  return (
    <g
      className={`bp-node ${selected ? 'is-selected' : ''}`}
      data-id={`v2-node-${node.id}`}
      transform={`translate(${node.x} ${node.y})`}
      onMouseDown={(event) => onMouseDown(event, node)}
      onDoubleClick={onDoubleClick}
    >
      <rect className="bp-card" width={NODE_W} height={height} rx={7} />
      <rect className="bp-card-head" width={NODE_W} height={NODE_HEAD} rx={7} />
      <text className="bp-node-title" x={10} y={20}>{node.label.length > 18 ? `${node.label.slice(0, 17)}…` : node.label}</text>
      <text className="bp-node-type" x={NODE_W - 10} y={20} textAnchor="end">{node.type}</text>
      {(node.errorCount > 0 || node.warnCount > 0) && (
        <g data-id={`v2-node-badge-${node.id}`}>
          <circle cx={NODE_W - 8} cy={NODE_HEAD + 10} r={9} className={node.errorCount > 0 ? 'v2-badge error' : 'v2-badge warn'} />
          <text className="v2-badge-text" x={NODE_W - 8} y={NODE_HEAD + 14} textAnchor="middle">
            {node.errorCount > 0 ? node.errorCount : node.warnCount}
          </text>
        </g>
      )}
      {node.inputs.map((port, index) => (
        <g key={`in-${port.name}`} className="v2-port-row">
          <text className="bp-port-label" x={10} y={NODE_HEAD + index * NODE_ROW + NODE_ROW / 2 + 4}>
            {port.label.length > 14 ? `${port.label.slice(0, 13)}…` : port.label}
          </text>
          <circle
            className={`bp-port-dot is-${port.channel}`}
            cx={0}
            cy={NODE_HEAD + index * NODE_ROW + NODE_ROW / 2}
            r={4.5}
            data-v2-port={`in|${node.id}|${port.name}|${port.channel}`}
          />
        </g>
      ))}
      {node.outputs.map((port, index) => (
        <g key={`out-${port.name}`} className="v2-port-row">
          <text className="bp-port-label out" x={NODE_W - 10} y={NODE_HEAD + index * NODE_ROW + NODE_ROW / 2 + 4}>
            {port.label.length > 14 ? `${port.label.slice(0, 13)}…` : port.label}
          </text>
          <circle
            className={`bp-port-dot is-${port.channel} is-source`}
            cx={NODE_W}
            cy={NODE_HEAD + index * NODE_ROW + NODE_ROW / 2}
            r={4.5}
            data-v2-port={`out|${node.id}|${port.name}|${port.channel}`}
            onMouseDown={(event) => onStartLink(event, node, port)}
          />
        </g>
      ))}
      <text className="bp-node-meta" x={10} y={NODE_HEAD + rows * NODE_ROW + 15}>{node.id}</text>
    </g>
  );
}

function PortTable({ node }: { node: CanvasNode }) {
  return (
    <div className="v2-inspector-section">
      <b>端口</b>
      {node.inputs.length === 0 && node.outputs.length === 0 && <span className="bp-note">没有解析出的端口。</span>}
      {node.inputs.map((port) => (
        <div key={`in-${port.name}`} className="v2-port-line">
          <span>入</span><code>{port.name}</code><span>{port.channel}/{port.valueType}</span>
        </div>
      ))}
      {node.outputs.map((port) => (
        <div key={`out-${port.name}`} className="v2-port-line">
          <span>出</span><code>{port.name}</code><span>{port.channel}/{port.valueType}</span>
        </div>
      ))}
    </div>
  );
}

function sourceDirOf(model: Record<string, unknown>, component: V2ModelComponent): string {
  const parentId = component.parent;
  if (!parentId) return '';
  const parent = asComponents(model).find((item) => item.id === parentId);
  return parent?.source_dir || `src/${parentId}`;
}

function BindingEditor({ component, resolvedNode, functions, moduleSourceDir, saving, onChange }: {
  component: V2ModelComponent;
  resolvedNode: V2ResolvedNode | undefined;
  functions: FunctionSymbol[];
  moduleSourceDir: string;
  saving: boolean;
  onChange: (id: string, phase: Phase, binding: V2FunctionBinding | null) => void;
}) {
  const role = resolvedNode?.role;
  const canBind = role === 'adapter' || role === 'preset' || !!component.bindings;
  if (!canBind) return null;

  const available = functions
    .filter((item) => item.kind === 'def')
    .filter((item) => !moduleSourceDir || item.scope === moduleSourceDir || item.scope.startsWith(`${moduleSourceDir}/`))
    .sort((a, b) => a.name.localeCompare(b.name));
  const inputs = dataPorts(resolvedNode?.inputs);
  const outputs = dataPorts(resolvedNode?.outputs);
  const props = Object.keys(component.props ?? {});
  const context = component.context;

  const bind = (phase: Phase, name: string) => {
    if (!name) { onChange(component.id, phase, null); return; }
    const binding = component.bindings?.[phase];
    if (binding?.function === name) return;
    const fn = available.find((item) => item.name === name);
    const args: V2BindingArg[] = [];
    let cursor = 0;
    for (const [index, param] of (fn?.params ?? []).entries()) {
      const contextBase = context?.c_type.replace(/^struct\s+/, '').replace(/\s*\*.*$/, '');
      const isContext = param.context || (!!contextBase && param.type.includes(contextBase));
      if (isContext) {
        args.push({ param: index, source: { kind: 'context' } });
        continue;
      }
      const port = inputs[cursor];
      if (port) {
        args.push({ param: index, source: { kind: 'port', name: port.name } });
        cursor += 1;
      }
    }
    onChange(component.id, phase, { function: name, args, returns: inferReturns(fn, outputs) });
  };

  return (
    <div className="v2-inspector-section" data-id="v2-binding-editor">
      <b>绑定</b>
      {PHASES.map((phase) => {
        const binding = component.bindings?.[phase];
        return (
          <div key={phase} className="v2-binding-phase">
            <label className="bp-field">
              <span>{phase} 函数</span>
              <select
                className="bp-select"
                value={binding?.function ?? ''}
                disabled={saving}
                aria-label={`${phase} 函数`}
                onChange={(event) => bind(phase, event.target.value)}
              >
                {phase !== 'run' && <option value="">未绑定</option>}
                {available.map((fn) => <option key={fn.name} value={fn.name}>{fn.name} · {fn.file}:{fn.line}</option>)}
                {binding && !available.some((fn) => fn.name === binding.function) && (
                  <option value={binding.function}>{binding.function}（未索引）</option>
                )}
              </select>
            </label>
            {binding && (
              <>
                <ReturnsEditor
                  binding={binding}
                  outputs={outputs}
                  disabled={saving}
                  onChange={(returns) => onChange(component.id, phase, { ...binding, returns })}
                />
                <ArgsEditor
                  binding={binding}
                  inputs={inputs}
                  props={props}
                  hasContext={!!context}
                  disabled={saving}
                  onChange={(args) => onChange(component.id, phase, { ...binding, args })}
                />
              </>
            )}
          </div>
        );
      })}
    </div>
  );
}

function inferReturns(fn: FunctionSymbol | undefined, outputs: V2ResolvedPort[]): V2FnReturns {
  const type = fn?.return_type.trim() ?? 'void';
  if (type === 'void') return { kind: 'void' };
  if (type.includes('status')) return { kind: 'status' };
  return outputs[0] ? { kind: 'value', port: outputs[0].name } : { kind: 'void' };
}

function ReturnsEditor({ binding, outputs, disabled, onChange }: {
  binding: V2FunctionBinding;
  outputs: V2ResolvedPort[];
  disabled: boolean;
  onChange: (returns: V2FnReturns) => void;
}) {
  return (
    <div className="v2-binding-row">
      <select
        className="bp-select"
        value={binding.returns.kind}
        disabled={disabled}
        aria-label="返回方式"
        onChange={(event) => {
          const kind = event.target.value as V2FnReturns['kind'];
          if (kind === 'value') onChange({ kind, port: binding.returns.port ?? outputs[0]?.name ?? '' });
          else onChange({ kind });
        }}
      >
        <option value="void">void</option>
        <option value="status">status</option>
        <option value="value">value</option>
      </select>
      {binding.returns.kind === 'value' && (
        <select
          className="bp-select"
          value={binding.returns.port ?? ''}
          disabled={disabled}
          aria-label="返回端口"
          onChange={(event) => onChange({ kind: 'value', port: event.target.value })}
        >
          <option value="">选择端口</option>
          {outputs.map((port) => <option key={port.name} value={port.name}>{port.name}</option>)}
        </select>
      )}
    </div>
  );
}

function ArgsEditor({ binding, inputs, props, hasContext, disabled, onChange }: {
  binding: V2FunctionBinding;
  inputs: V2ResolvedPort[];
  props: string[];
  hasContext: boolean;
  disabled: boolean;
  onChange: (args: V2BindingArg[]) => void;
}) {
  if (!binding.args.length) return <span className="bp-note">这个绑定没有参数映射。</span>;
  const encode = (source: V2ArgumentSource | undefined): string => {
    if (!source) return '';
    if (source.kind === 'port') return `port:${source.name ?? ''}`;
    if (source.kind === 'prop') return `prop:${source.name ?? ''}`;
    if (source.kind === 'output') return `output:${source.port ?? ''}`;
    return 'context';
  };
  return (
    <div className="v2-args">
      {binding.args.map((argument) => (
        <div key={argument.param} className="v2-binding-row">
          <span className="bp-note">参数 {argument.param}</span>
          <select
            className="bp-select"
            value={encode(argument.source)}
            disabled={disabled}
            aria-label={`参数 ${argument.param} 来源`}
            onChange={(event) => {
              const raw = event.target.value;
              const args = binding.args.filter((item) => item.param !== argument.param);
              if (raw) args.push({ param: argument.param, source: decodeSource(raw) });
              args.sort((a, b) => a.param - b.param);
              onChange(args);
            }}
          >
            <option value="">未映射</option>
            {inputs.map((port) => <option key={`port-${port.name}`} value={`port:${port.name}`}>输入 · {port.name}</option>)}
            {props.map((name) => <option key={`prop-${name}`} value={`prop:${name}`}>属性 · {name}</option>)}
            {hasContext && <option value="context">上下文</option>}
          </select>
        </div>
      ))}
    </div>
  );
}

function decodeSource(raw: string): V2ArgumentSource {
  if (raw === 'context') return { kind: 'context' };
  const [kind, value] = raw.split(':');
  if (kind === 'prop') return { kind: 'prop', name: value };
  if (kind === 'output') return { kind: 'output', port: value };
  return { kind: 'port', name: value };
}
