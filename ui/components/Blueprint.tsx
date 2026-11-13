import { useCallback, useEffect, useMemo, useState } from 'react';
import { BlueprintCanvas } from './BlueprintCanvas';
import { COMPONENTS } from '../registry';
import type { EfwModel, FunctionSymbol } from '../types';

// 蓝图：efw.json 的自定义编辑器（Qt 方案形式）。
// 层级图：主蓝图（根）→ module 组件是子蓝图容器；状态机及其状态节点留在所属画布同层。
// 编辑的是模型草稿；保存 = 序列化 → file.write('efw.json') 走 revision 链（由 Editor 注入 onSave）。

export function serializeBlueprint(m: EfwModel): string {
  const out: Record<string, unknown> = { version: 1, name: m.name };
  if (m.tick_ms !== undefined) out.tick_ms = m.tick_ms;
  if (m.platform !== undefined) out.platform = m.platform;
  for (const k of ['signals', 'events', 'flows', 'machines', 'components', 'links'] as const) {
    const v = m[k];
    if (Array.isArray(v) && v.length) out[k] = v;
  }
  return JSON.stringify(out, null, 2) + '\n';
}

export function Blueprint({ model, draft, functions, locked, registerSave, onDirtyChange, onSave, onDraftChange, focus, onCreateModule, onSourcePropertyChange }: {
  model: EfwModel;
  draft: EfwModel;
  functions: FunctionSymbol[];            // 源码扫描出的函数：供语义卡片绑定
  locked: boolean;                       // efw.json 文本 Tab 有未保存修改 → 锁定编辑
  registerSave: (fn: () => Promise<void>) => void;
  onDirtyChange: (dirty: boolean) => void;
  onSave: (content: string) => Promise<void>;
  onDraftChange: (draft: EfwModel) => void;
  onCreateModule: (moduleId: string, sourceDir: string) => void;
  onSourcePropertyChange: (functionName: string, property: string, value: number | boolean) => Promise<void>;
  focus?: { graphId?: string; nodeId?: string; token: number } | null;
}) {
  const base = useMemo(() => serializeBlueprint(model), [model]);
  const [graphId, setGraphId] = useState<string | undefined>(undefined);   // 当前所在层级（undefined = 主蓝图）
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [focusNode, setFocusNode] = useState<string | null>(null);

  const text = useMemo(() => serializeBlueprint(draft), [draft]);
  const dirty = text !== base;
  useEffect(() => { onDirtyChange(dirty); }, [dirty, onDirtyChange]);

  // 侧栏树导航：进入对应层级并选中目标
  useEffect(() => {
    if (!focus) return;
    setGraphId(focus.graphId);
    setFocusNode(focus.nodeId ?? null);
  }, [focus?.token]); // eslint-disable-line react-hooks/exhaustive-deps

  const save = useCallback(async () => {
    if (locked || saving || !dirty) return;
    setSaving(true);
    setError(null);
    try {
      await onSave(text);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }, [locked, saving, dirty, onSave, text]);
  useEffect(() => { registerSave(save); return () => registerSave(() => Promise.resolve()); }, [registerSave, save]);

  const patch = useCallback((mut: (m: EfwModel) => EfwModel) => onDraftChange(mut(structuredClone(draft))), [draft, onDraftChange]);

  const currentModule = graphId ? (draft.components ?? []).find((c) => c.id === graphId) : undefined;
  const graphTitle = currentModule ? (currentModule.label || COMPONENTS[currentModule.type]?.label || currentModule.id) : '主蓝图';

  return (
    <div className="blueprint" data-id="blueprint">
      <div className="bp-head">
        <div className="bp-crumbs">
          <button className={`bp-crumb ${!graphId ? 'active' : ''}`} disabled={!graphId} onClick={() => setGraphId(undefined)}>主蓝图</button>
          {currentModule && (
            <>
              <span className="bp-crumb-sep">›</span>
              <span className="bp-crumb active">{graphTitle}</span>
            </>
          )}
        </div>
        <button className="btn primary bp-save" data-id="bp-save" disabled={locked || !dirty || saving} onClick={() => void save()}>
          {saving ? '保存中…' : dirty ? '保存 efw.json' : '已保存'}
        </button>
      </div>

      <div className="bp-explainer">
        <div className="bp-explainer-copy">
          <strong>{graphTitle}</strong>
          <span>{currentModule ? '这里放模块内部的任务和函数，主蓝图只看模块之间的关系。' : '先看模块之间怎么协作，再双击模块查看任务、函数和端口。'}</span>
        </div>
        <div className="bp-legend" aria-label="蓝图图例">
          <span><i className="bp-legend-dot data" />数据</span>
          <span><i className="bp-legend-dot event" />事件</span>
          <span><i className="bp-legend-box" />模块可进入</span>
        </div>
      </div>

      {locked && <p className="bp-banner" role="alert">efw.json 在文本编辑器里有未保存修改——请先在那里保存或关闭，再使用蓝图。</p>}
      {error && <p className="bp-banner error" role="alert">{error}</p>}

      <div className="bp-body bp-arch-body">
        <BlueprintCanvas
          model={draft}
          parentId={graphId}
          locked={locked}
          onChange={patch}
          onEnterModule={setGraphId}
           focusNodeId={focusNode}
            functions={functions}
            onCreateModule={onCreateModule}
            onSourcePropertyChange={onSourcePropertyChange}
          />
      </div>
    </div>
  );
}
