import { useCallback, useEffect, useRef, useState } from 'react';
import { call, RpcError } from '../rpc';
import type {
  BlueprintLayout, FunctionSymbol, LayoutWarning, V2Check, V2Commit, V2Diagnostic, V2Preview,
} from '../types';
import { V2Canvas, type V2CanvasSaved } from './V2Canvas';

interface Props {
  path: string;
  onGenerated: (generated: string[]) => void;
  layout?: BlueprintLayout;
  layoutError?: { code: string; message: string } | null;
  layoutWarnings?: LayoutWarning[];
  model: Record<string, unknown>;
  modelRevision: string;
  layoutRevision: string;
  functions: FunctionSymbol[];
  onSaved: (next: V2CanvasSaved) => void;
  onDiagnostics?: (diagnostics: V2Diagnostic[]) => void;
  refreshToken?: number;
}

const EMPTY_LAYOUT: BlueprintLayout = { version: 1, nodes: {}, views: {} };

function operationId(): string {
  const crypto = globalThis.crypto as Crypto | undefined;
  if (crypto?.randomUUID) return crypto.randomUUID();
  return `generate-${Date.now().toString(36)}`;
}

export function V2PlanPanel({
  path, onGenerated, layoutError, layoutWarnings = [], layout = EMPTY_LAYOUT,
  model, modelRevision, layoutRevision, functions, onSaved, onDiagnostics, refreshToken = 0,
}: Props) {
  const [checked, setChecked] = useState<V2Check | null>(null);
  const [preview, setPreview] = useState<V2Preview | null>(null);
  const [commit, setCommit] = useState<V2Commit | null>(null);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    setBusy(true);
    setMessage('');
    setPreview(null);
    setCommit(null);
    try {
      const result = await call<V2Check>('blueprint.check', { path });
      setChecked(result);
      setMessage(result.ok ? '检查通过。' : '检查未通过，请修复诊断后重试。');
    } catch (error) {
      setChecked(null);
      setMessage((error as RpcError).message ?? String(error));
    } finally {
      setBusy(false);
    }
  }, [path]);

  useEffect(() => { void refresh(); }, [refresh]);

  // 外部（文本保存 efw.json / 索引更新）要求重新检查时使用；画布自己的保存已带回 analysis。
  const refreshRef = useRef(refreshToken);
  useEffect(() => {
    if (refreshToken === refreshRef.current) return;
    refreshRef.current = refreshToken;
    void refresh();
  }, [refresh, refreshToken]);

  useEffect(() => {
    onDiagnostics?.(checked?.diagnostics ?? []);
  }, [checked, onDiagnostics]);

  const runPreview = async () => {
    setBusy(true);
    setMessage('');
    try {
      const result = await call<V2Preview>('generate.v2.preview', { path });
      setPreview(result);
      setMessage(result.ok ? '预览已生成，请确认文件后提交。' : '生成检查未通过。');
    } catch (error) {
      setPreview(null);
      setMessage((error as RpcError).message ?? String(error));
    } finally {
      setBusy(false);
    }
  };

  const runCommit = async () => {
    if (!preview?.ok || !preview.token) return;
    setBusy(true);
    setMessage('');
    try {
      const result = await call<V2Commit>('generate.v2.commit', {
        path,
        token: preview.token,
        operation_id: operationId(),
      });
      setCommit(result);
      onGenerated(result.generated);
      setMessage(result.replayed ? '该 operation-id 已提交过，返回历史结果。' : '生成物已提交。');
    } catch (error) {
      setMessage((error as RpcError).message ?? String(error));
    } finally {
      setBusy(false);
    }
  };

  const resolved = checked?.resolved ?? {};
  const count = (key: string) => Array.isArray(resolved[key]) ? (resolved[key] as unknown[]).length : 0;
  const taskOrder = checked?.plan?.task_order ?? [];
  const diagnostics = commit?.diagnostics ?? preview?.diagnostics ?? checked?.diagnostics ?? [];

  return (
    <div className="v2-page" data-id="v2-plan-panel">
      <V2Canvas
        path={path}
        model={model}
        layout={layout}
        modelRevision={modelRevision}
        layoutRevision={layoutRevision}
        resolved={checked?.resolved}
        diagnostics={checked?.diagnostics ?? []}
        functions={functions}
        onSaved={(next) => {
          // 保存后的分析可能因 schema 错误没有 resolved；保留上一份端口图，避免画布突然失去端口。
          setChecked((current) => {
            if (!next.analysis) return current;
            if (next.analysis.resolved || !current) return next.analysis;
            return { ...next.analysis, resolved: current.resolved };
          });
          onSaved(next);
        }}
      />
      <div className="v2-card">
        <h3>蓝图 v2 执行计划</h3>
        <p className="v2-hint">
          只读视图：端口、任务顺序与诊断全部来自编译器。生成采用“预览 → 显式提交”，提交前不会写入 generated/。
        </p>
        <div className="v2-actions">
          <button className="btn" data-id="v2-check" disabled={busy} onClick={() => void refresh()}>重新检查</button>
          <button className="btn" data-id="v2-preview" disabled={busy || !checked?.ok} onClick={() => void runPreview()}>生成预览</button>
          <button className="btn primary" data-id="v2-commit" disabled={busy || !preview?.ok} onClick={() => void runCommit()}>提交生成</button>
          {checked?.input_fingerprint && <span className="v2-token" title={checked.input_fingerprint}>fingerprint {checked.input_fingerprint.slice(0, 12)}…</span>}
        </div>
        {message && <p className="v2-message" data-id="v2-message">{message}</p>}
        {(layoutError || layoutWarnings.length > 0) && (
          <div className="v2-layout-warning" data-id="v2-layout-warning">
            {layoutError && <p>{layoutError.code}：{layoutError.message}</p>}
            {layoutWarnings.map((item) => (
              <p key={`${item.code}-${item.node_id ?? item.message}`}>
                {item.code}：{item.message}
              </p>
            ))}
          </div>
        )}
        {checked && (
          <>
            <div className="v2-stats" data-id="v2-stats">
              <span>tasks {taskOrder.length}</span>
              <span>nodes {count('nodes')}</span>
              <span>slots {count('slots')}</span>
              <span>topics {count('topics')}</span>
              <span>contexts {count('contexts')}</span>
            </div>
            <div className="v2-tasks" data-id="v2-task-order">
              {taskOrder.length === 0 ? <span className="v2-hint">没有可执行任务。</span> : taskOrder.map((id) => <code key={id}>{id}</code>)}
            </div>
          </>
        )}
        {preview?.ok && (
          <ul className="v2-files" data-id="v2-files">
            {preview.files.map((file) => (
              <li key={file.name}><code>{file.name}</code><span>{file.sha256.slice(0, 12)}…</span></li>
            ))}
          </ul>
        )}
        {commit?.ok && (
          <p className="v2-counts" data-id="v2-committed">
            已写入 {commit.files.length} 个文件：{commit.files.map((file) => file.name).join('、')}
          </p>
        )}
        {diagnostics.length > 0 && (
          <div className="v2-diagnostics" data-id="v2-diagnostics">
            {diagnostics.map((item) => (
              <div key={item.id} className={`diag-row ${item.level}`} title={item.hint}>
                <span className="lvl">{item.level}</span>
                <span className="msg">{item.message}</span>
                <span className="at">{item.code}{item.reason ? ` · ${item.reason}` : ''}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
