import { useCallback, useEffect, useRef, useState } from 'react';
import { call, RpcError } from '../rpc';
import type { BlueprintLayout, BlueprintSaveResult, V2Check } from '../types';

// v2 蓝图编辑状态机：本地不可变模型 + 串行保存 + 有界撤销栈。
// 画布只负责交互和渲染，保存协议（operation_id、双 revision、幂等）集中在这里。

export interface BlueprintSnapshot {
  model: Record<string, unknown>;
  layout: BlueprintLayout;
}

export interface V2BlueprintSaved extends BlueprintSnapshot {
  modelRevision: string;
  layoutRevision: string;
  analysis: V2Check | null;
}

interface Options {
  path: string;
  model: Record<string, unknown>;
  layout: BlueprintLayout;
  modelRevision: string;
  layoutRevision: string;
  onSaved: (next: V2BlueprintSaved) => void;
}

const HISTORY_LIMIT = 50;

function newOperationId(): string {
  const crypto = globalThis.crypto as Crypto | undefined;
  if (crypto?.randomUUID) return crypto.randomUUID();
  return `save-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export function useV2Blueprint({
  path, model, layout, modelRevision, layoutRevision, onSaved,
}: Options) {
  const [localModel, setLocalModel] = useState(model);
  const [localLayout, setLocalLayout] = useState(layout);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState('');
  const [historyVersion, setHistoryVersion] = useState(0);

  const modelRef = useRef(localModel);
  const layoutRef = useRef(localLayout);
  const modelRevRef = useRef(modelRevision);
  const layoutRevRef = useRef(layoutRevision);
  const savingRef = useRef(false);
  const pendingRef = useRef<BlueprintSnapshot | null>(null);
  const historyRef = useRef<{ past: BlueprintSnapshot[]; future: BlueprintSnapshot[] }>({ past: [], future: [] });
  const flashTimerRef = useRef<number | null>(null);
  const onSavedRef = useRef(onSaved);

  modelRef.current = localModel;
  layoutRef.current = localLayout;
  onSavedRef.current = onSaved;

  const flash = useCallback((text: string) => {
    setMessage(text);
    if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current);
    flashTimerRef.current = window.setTimeout(() => {
      flashTimerRef.current = null;
      setMessage((current) => (current === text ? '' : current));
    }, 3200);
  }, []);

  useEffect(() => () => {
    if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current);
  }, []);

  // 外部 revision（重新打开工程、文本编辑保存 efw.json）改变时整体替换；
  // 自己保存时会先更新 ref，因此这里不会把本地新编辑冲掉。
  useEffect(() => {
    if (modelRevRef.current === modelRevision) return;
    modelRevRef.current = modelRevision;
    modelRef.current = model;
    setLocalModel(model);
    historyRef.current = { past: [], future: [] };
    setHistoryVersion((value) => value + 1);
  }, [modelRevision, model]);

  useEffect(() => {
    if (layoutRevRef.current === layoutRevision) return;
    layoutRevRef.current = layoutRevision;
    layoutRef.current = layout;
    setLocalLayout(layout);
  }, [layoutRevision, layout]);

  const record = useCallback((snapshot: BlueprintSnapshot) => {
    const history = historyRef.current;
    history.past = [...history.past, snapshot].slice(-HISTORY_LIMIT);
    history.future = [];
    setHistoryVersion((value) => value + 1);
  }, []);

  const persist = useCallback(async (snapshot: BlueprintSnapshot) => {
    if (savingRef.current) {
      pendingRef.current = snapshot;
      return;
    }
    savingRef.current = true;
    setSaving(true);
    try {
      const result = await call<BlueprintSaveResult>('blueprint.save', {
        path,
        operation_id: newOperationId(),
        model: snapshot.model,
        layout: snapshot.layout,
        revisions: { model: modelRevRef.current, layout: layoutRevRef.current },
      });
      modelRevRef.current = result.revisions['efw.json'] ?? modelRevRef.current;
      layoutRevRef.current = result.revisions['layout.json'] ?? layoutRevRef.current;
      // 保存期间用户又编辑过：不要用旧快照覆盖当前画布，等 pending 落盘后再上报。
      if (modelRef.current === snapshot.model && layoutRef.current === snapshot.layout) {
        onSavedRef.current({
          model: snapshot.model,
          layout: snapshot.layout,
          modelRevision: modelRevRef.current,
          layoutRevision: layoutRevRef.current,
          analysis: result.analysis,
        });
        if (result.analysis && !result.analysis.ok) flash('已保存；检查发现错误，请在下方诊断中查看。');
        else if (result.analysis_error) flash(`已保存；分析失败：${result.analysis_error.message}`);
      }
    } catch (error) {
      flash(`保存失败：${(error as RpcError).message ?? String(error)}`);
    } finally {
      savingRef.current = false;
      setSaving(false);
      const pending = pendingRef.current;
      pendingRef.current = null;
      if (pending) void persist(pending);
    }
  }, [flash, path]);

  /** 语义编辑：默认记录撤销点并立即保存。 */
  const apply = useCallback((next: BlueprintSnapshot, options: { history?: boolean; persist?: boolean } = {}) => {
    const { history = true, persist: shouldPersist = true } = options;
    if (history) record({ model: modelRef.current, layout: layoutRef.current });
    modelRef.current = next.model;
    layoutRef.current = next.layout;
    setLocalModel(next.model);
    setLocalLayout(next.layout);
    if (shouldPersist) void persist(next);
  }, [persist, record]);

  /** 拖动/缩放过程中的连续布局更新，不写历史也不发请求。 */
  const setLayoutLive = useCallback((next: BlueprintLayout) => {
    layoutRef.current = next;
    setLocalLayout(next);
  }, []);

  /** 拖动结束时只记录一个撤销点，然后保存最终坐标。 */
  const commitLayout = useCallback((before: BlueprintLayout) => {
    record({ model: modelRef.current, layout: before });
    void persist({ model: modelRef.current, layout: layoutRef.current });
  }, [persist, record]);

  const undo = useCallback(() => {
    const history = historyRef.current;
    const previous = history.past.pop();
    if (!previous) return;
    history.future = [{ model: modelRef.current, layout: layoutRef.current }, ...history.future].slice(0, HISTORY_LIMIT);
    modelRef.current = previous.model;
    layoutRef.current = previous.layout;
    setLocalModel(previous.model);
    setLocalLayout(previous.layout);
    setHistoryVersion((value) => value + 1);
    void persist(previous);
  }, [persist]);

  const redo = useCallback(() => {
    const history = historyRef.current;
    const next = history.future.shift();
    if (!next) return;
    history.past = [...history.past, { model: modelRef.current, layout: layoutRef.current }].slice(-HISTORY_LIMIT);
    modelRef.current = next.model;
    layoutRef.current = next.layout;
    setLocalModel(next.model);
    setLocalLayout(next.layout);
    setHistoryVersion((value) => value + 1);
    void persist(next);
  }, [persist]);

  const canUndo = historyRef.current.past.length > 0;
  const canRedo = historyRef.current.future.length > 0;
  // historyVersion 是渲染触发器；这里显式读取，避免裁剪历史后按钮状态不更新。
  void historyVersion;

  return {
    model: localModel,
    layout: localLayout,
    modelRef,
    layoutRef,
    saving,
    savingRef,
    message,
    flash,
    apply,
    setLayoutLive,
    commitLayout,
    persist,
    undo,
    redo,
    canUndo,
    canRedo,
  };
}
