import { useCallback, useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react';
import { contentBounds, type CanvasNode, type CanvasPort, type CanvasView } from '../components/v2CanvasModel';
import { moveNodes } from '../components/v2BlueprintController';
import type { BlueprintLayout } from '../types';
import type { CanvasSelection } from './useCanvasSelection';

const GRID = 10;
const MIN_SCALE = 0.05;
const MAX_SCALE = 2.5;

function isEditableTarget(target: EventTarget | null): boolean {
  return target instanceof Element && !!target.closest('input, select, textarea, [contenteditable="true"], .monaco-editor, [role="menu"], [role="dialog"]');
}

export type CanvasDrag =
  | { mode: 'node'; id: string; dx: number; dy: number; moved: boolean; origins: Record<string, { x: number; y: number }>; base: BlueprintLayout }
  | { mode: 'pan'; sx: number; sy: number; tx: number; ty: number; moved: boolean }
  | { mode: 'link'; from: string; channel: 'data' | 'event'; x: number; y: number; moved: boolean }
  | null;

export interface LinkDrop {
  model: Record<string, unknown>;
  fromNode: string;
  fromPort: string;
  toNode: string;
  toPort: string;
  channel: 'data' | 'event';
}

interface Options {
  graphId: string | undefined;
  nodes: CanvasNode[];
  selection: CanvasSelection;
  layoutRef: { current: BlueprintLayout };
  modelRef: { current: Record<string, unknown> };
  apply: (next: { model: Record<string, unknown>; layout: BlueprintLayout }, options?: { history?: boolean; persist?: boolean }) => void;
  setLayoutLive: (layout: BlueprintLayout) => void;
  commitLayout: (before: BlueprintLayout) => void;
  flash: (message: string) => void;
  selectNodes: (ids: string[]) => void;
  toggleNode: (id: string) => void;
  onLinkDrop: (drop: LinkDrop) => void | Promise<void>;
}

export function useCanvasInteraction({
  graphId, nodes, selection, layoutRef, modelRef, apply, setLayoutLive, commitLayout,
  flash, selectNodes, toggleNode, onLinkDrop,
}: Options) {
  const [view, setView] = useState<CanvasView>({ tx: 40, ty: 20, scale: 1 });
  const [drag, setDrag] = useState<CanvasDrag>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<CanvasDrag>(null);
  const viewRef = useRef(view);
  const graphRef = useRef(graphId);
  const spacePressedRef = useRef(false);
  graphRef.current = graphId;
  viewRef.current = view;
  dragRef.current = drag;

  const nodeById = useRef(new Map<string, CanvasNode>());
  nodeById.current = new Map(nodes.map((node) => [node.id, node]));

  const cancelViewSave = useCallback(() => {
    if (dragRef.current?.mode !== 'pan') return;
    dragRef.current = null;
    setDrag(null);
  }, []);

  useEffect(() => {
    cancelViewSave();
    dragRef.current = null;
    setDrag(null);
    const next = graphId ? (layoutRef.current.views[graphId] ?? { tx: 40, ty: 20, scale: 1 }) : { tx: 40, ty: 20, scale: 1 };
    viewRef.current = next;
    setView(next);
  }, [cancelViewSave, graphId, layoutRef]);

  const worldPoint = useCallback((clientX: number, clientY: number) => {
    const rect = wrapRef.current?.getBoundingClientRect();
    if (!rect) return { x: 0, y: 0 };
    return {
      x: (clientX - rect.left - viewRef.current.tx) / viewRef.current.scale,
      y: (clientY - rect.top - viewRef.current.ty) / viewRef.current.scale,
    };
  }, []);

  const scheduleViewSave = useCallback((snapshot: CanvasView) => {
    if (!graphId || graphRef.current !== graphId) return;
    const views = { ...layoutRef.current.views, [graphId]: snapshot };
    apply({ model: modelRef.current, layout: { ...layoutRef.current, views } }, { history: false });
  }, [apply, graphId, layoutRef, modelRef]);

  const beginPan = useCallback((event: ReactMouseEvent) => {
    event.preventDefault();
    event.stopPropagation();
    cancelViewSave();
    wrapRef.current?.focus({ preventScroll: true });
    const current = viewRef.current;
    const next: CanvasDrag = {
      mode: 'pan', sx: event.clientX, sy: event.clientY,
      tx: current.tx, ty: current.ty, moved: false,
    };
    dragRef.current = next;
    setDrag(next);
  }, [cancelViewSave]);

  const startNodeDrag = useCallback((event: ReactMouseEvent<SVGGElement>, node: CanvasNode) => {
    if (event.button === 1 || (event.button === 0 && spacePressedRef.current)) {
      beginPan(event);
      return;
    }
    if (event.button !== 0) return;
    event.stopPropagation();
    if (event.shiftKey) {
      toggleNode(node.id);
      return;
    }
    const ids = selection.nodes.includes(node.id) ? selection.nodes : [node.id];
    selectNodes(ids);
    const point = worldPoint(event.clientX, event.clientY);
    const origins: Record<string, { x: number; y: number }> = {};
    for (const id of ids) {
      const target = nodeById.current.get(id);
      if (target) origins[id] = { x: target.x, y: target.y };
    }
    const next: CanvasDrag = {
      mode: 'node', id: node.id, dx: point.x - node.x, dy: point.y - node.y, moved: false,
      origins, base: layoutRef.current,
    };
    dragRef.current = next;
    setDrag(next);
  }, [beginPan, layoutRef, selectNodes, selection.nodes, toggleNode, worldPoint]);

  const startLinkDrag = useCallback((event: ReactMouseEvent<SVGCircleElement>, node: CanvasNode, port: CanvasPort) => {
    if (event.button === 1 || (event.button === 0 && spacePressedRef.current)) {
      beginPan(event);
      return;
    }
    if (event.button !== 0) return;
    event.stopPropagation();
    const point = worldPoint(event.clientX, event.clientY);
    const next: CanvasDrag = {
      mode: 'link', from: `${node.id}.${port.name}`, channel: port.channel,
      x: point.x, y: point.y, moved: false,
    };
    dragRef.current = next;
    setDrag(next);
  }, [beginPan, worldPoint]);

  useEffect(() => {
    if (!drag) return;
    const onMove = (event: MouseEvent) => {
      const current = dragRef.current;
      if (!current) return;
      const rect = wrapRef.current?.getBoundingClientRect();
      if (!rect) return;
      const currentView = viewRef.current;
      if (current.mode === 'node') {
        const point = {
          x: (event.clientX - rect.left - currentView.tx) / currentView.scale - current.dx,
          y: (event.clientY - rect.top - currentView.ty) / currentView.scale - current.dy,
        };
        const snapped = { x: Math.round(point.x / GRID) * GRID, y: Math.round(point.y / GRID) * GRID };
        const origin = current.origins[current.id];
        const dx = snapped.x - (origin?.x ?? snapped.x);
        const dy = snapped.y - (origin?.y ?? snapped.y);
        const positions: Record<string, { x: number; y: number }> = {};
        for (const [id, start] of Object.entries(current.origins)) {
          positions[id] = { x: start.x + dx, y: start.y + dy };
        }
        setLayoutLive(moveNodes(layoutRef.current, positions));
        dragRef.current = { ...current, moved: true };
        setDrag(dragRef.current);
      } else if (current.mode === 'pan') {
        const nextView = {
          ...currentView,
          tx: current.tx + (event.clientX - current.sx),
          ty: current.ty + (event.clientY - current.sy),
        };
        viewRef.current = nextView;
        setView(nextView);
        scheduleViewSave(nextView);
        dragRef.current = { ...current, moved: true };
        setDrag(dragRef.current);
      } else {
        const next = {
          ...current,
          x: (event.clientX - rect.left - currentView.tx) / currentView.scale,
          y: (event.clientY - rect.top - currentView.ty) / currentView.scale,
          moved: true,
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
        if (current.moved) commitLayout(current.base);
        return;
      }
      if (current.mode === 'pan') return;
      if (!current.moved) return;
      const target = (event.target as Element | null)?.closest?.('[data-v2-port]') as HTMLElement | null;
      const spec = target?.dataset.v2Port;
      if (!spec) {
        flash('连线必须落在输入端口上');
        return;
      }
      const [side, nodeId, port, channel] = spec.split('|');
      if (side !== 'in') {
        flash('连线必须从输出端口接到输入端口');
        return;
      }
      if (channel !== current.channel) {
        flash(`通道不匹配：${current.channel} → ${channel}`);
        return;
      }
      const [fromNode, fromPort] = current.from.split('.');
      if (`${nodeId}.${port}` === current.from) {
        flash('不能连到自己');
        return;
      }
      void onLinkDrop({
        model: modelRef.current,
        fromNode,
        fromPort,
        toNode: nodeId,
        toPort: port,
        channel: current.channel,
      });
    };

    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    return () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
  }, [commitLayout, drag, flash, layoutRef, modelRef, onLinkDrop, scheduleViewSave, setLayoutLive]);

  const onCanvasMouseDown = useCallback((event: ReactMouseEvent<HTMLDivElement>) => {
    if (isEditableTarget(event.target)) return;
    if (event.button === 1 || (event.button === 0 && spacePressedRef.current)) {
      beginPan(event);
      return;
    }
    if (event.button !== 0) return;
    const target = event.target as Element;
    if (target === event.currentTarget || target.tagName === 'svg' || target.classList.contains('bp-grid')) {
      selectNodes([]);
      beginPan(event);
    }
  }, [beginPan, selectNodes]);

  const zoomAt = useCallback((factor: number, clientX: number, clientY: number) => {
    const rect = wrapRef.current?.getBoundingClientRect();
    if (!rect) return;
    const cx = clientX - rect.left;
    const cy = clientY - rect.top;
    const current = viewRef.current;
    const scale = Math.min(MAX_SCALE, Math.max(MIN_SCALE, current.scale * factor));
    const next = {
      scale,
      tx: cx - ((cx - current.tx) / current.scale) * scale,
      ty: cy - ((cy - current.ty) / current.scale) * scale,
    };
    viewRef.current = next;
    setView(next);
    scheduleViewSave(next);
  }, [scheduleViewSave]);

  const fitView = useCallback(() => {
    const rect = wrapRef.current?.getBoundingClientRect();
    if (!rect || nodes.length === 0) return;
    const bounds = contentBounds(nodes);
    const margin = 30;
    const scale = Math.max(MIN_SCALE, Math.min(
      MAX_SCALE,
      (rect.width - margin * 2) / Math.max(1, bounds.maxX - bounds.minX),
      (rect.height - margin * 2) / Math.max(1, bounds.maxY - bounds.minY),
    ));
    const next = {
      scale,
      tx: rect.width / 2 - ((bounds.minX + bounds.maxX) / 2) * scale,
      ty: rect.height / 2 - ((bounds.minY + bounds.maxY) / 2) * scale,
    };
    viewRef.current = next;
    setView(next);
    scheduleViewSave(next);
  }, [nodes, scheduleViewSave]);

  useEffect(() => {
    const canvas = wrapRef.current;
    if (!canvas) return;
    const onWheel = (event: WheelEvent) => {
      if (isEditableTarget(event.target)) return;
      event.preventDefault();
      event.stopPropagation();
      if (dragRef.current) return;
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? canvas.clientHeight : 1;
      const dx = event.deltaX * unit;
      const dy = event.deltaY * unit;
      if (event.ctrlKey || event.metaKey) {
        zoomAt(Math.exp(-dy * 0.002), event.clientX, event.clientY);
        return;
      }
      const current = viewRef.current;
      const next = {
        ...current,
        tx: current.tx - (event.shiftKey ? dx || dy : dx),
        ty: current.ty - (event.shiftKey ? 0 : dy),
      };
      viewRef.current = next;
      setView(next);
      scheduleViewSave(next);
    };
    canvas.addEventListener('wheel', onWheel, { passive: false });
    return () => canvas.removeEventListener('wheel', onWheel);
  }, [scheduleViewSave, zoomAt]);

  useEffect(() => {
    const canvas = wrapRef.current;
    if (!canvas) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || !canvas.contains(document.activeElement) || isEditableTarget(event.target)) return;
      const mod = event.ctrlKey || event.metaKey;
      if (event.code === 'Space' && !mod && !event.altKey) {
        event.preventDefault();
        spacePressedRef.current = true;
        return;
      }
      if (!mod || event.altKey || dragRef.current) return;
      if (!['+', '=', '-', '_', '0'].includes(event.key)) return;
      event.preventDefault();
      event.stopPropagation();
      if (event.key === '0') {
        fitView();
        return;
      }
      const rect = canvas.getBoundingClientRect();
      zoomAt(event.key === '-' || event.key === '_' ? 1 / 1.2 : 1.2, rect.left + rect.width / 2, rect.top + rect.height / 2);
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.code === 'Space') spacePressedRef.current = false;
    };
    const clearSpace = () => { spacePressedRef.current = false; };
    const onFocusOut = (event: FocusEvent) => {
      if (!(event.relatedTarget instanceof Node) || !canvas.contains(event.relatedTarget)) clearSpace();
    };
    canvas.addEventListener('keydown', onKeyDown, true);
    canvas.addEventListener('focusout', onFocusOut);
    window.addEventListener('keyup', onKeyUp);
    window.addEventListener('blur', clearSpace);
    return () => {
      canvas.removeEventListener('keydown', onKeyDown, true);
      canvas.removeEventListener('focusout', onFocusOut);
      window.removeEventListener('keyup', onKeyUp);
      window.removeEventListener('blur', clearSpace);
    };
  }, [fitView, zoomAt]);

  const revealNodes = useCallback((targets: CanvasNode[]): boolean => {
    cancelViewSave();
    const rect = wrapRef.current?.getBoundingClientRect();
    if (!rect?.width || !rect.height || !targets.length) return false;
    dragRef.current = null;
    setDrag(null);
    const bounds = contentBounds(targets);
    const scale = Math.max(MIN_SCALE, Math.min(
      1,
      (rect.width - 96) / Math.max(1, bounds.maxX - bounds.minX),
      (rect.height - 96) / Math.max(1, bounds.maxY - bounds.minY),
    ));
    const next = {
      scale,
      tx: rect.width / 2 - (bounds.minX + bounds.maxX) / 2 * scale,
      ty: rect.height / 2 - (bounds.minY + bounds.maxY) / 2 * scale,
    };
    viewRef.current = next;
    setView(next);
    return true;
  }, [cancelViewSave]);

  return {
    wrapRef,
    view,
    drag,
    startNodeDrag,
    startLinkDrag,
    onCanvasMouseDown,
    fitView,
    revealNodes,
    cancelViewSave,
  };
}
