import { useState } from 'react';
import { call, RpcError } from '../rpc';
import type { MigrationCommit, MigrationPreview } from '../types';

interface Props {
  path: string;
  onMigrated: () => Promise<void> | void;
}

function operationId(): string {
  const crypto = globalThis.crypto as Crypto | undefined;
  if (crypto?.randomUUID) return crypto.randomUUID();
  return `migrate-${Date.now().toString(36)}`;
}

export function MigrationPanel({ path, onMigrated }: Props) {
  const [cType, setCType] = useState('');
  const [cHeader, setCHeader] = useState('');
  const [accessor, setAccessor] = useState('');
  const [definesText, setDefinesText] = useState('');
  const [preview, setPreview] = useState<MigrationPreview | null>(null);
  const [commit, setCommit] = useState<MigrationCommit | null>(null);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);

  const context = () => {
    if (!cType && !cHeader) return undefined;
    return {
      c_type: cType,
      header: cHeader,
      ...(accessor ? { accessor } : {}),
    };
  };

  const defines = () => {
    const result: Record<string, string> = {};
    for (const line of definesText.split(/\r?\n/)) {
      const text = line.trim();
      if (!text) continue;
      const name = text.split('=')[0]?.trim();
      if (!name) continue;
      result[name] = text.slice(name.length + 1);
    }
    return result;
  };

  const runPreview = async () => {
    setBusy(true);
    setMessage('');
    setCommit(null);
    try {
      const result = await call<MigrationPreview>('project.migrate.preview', {
        path,
        context: context(),
        defines: defines(),
      });
      setPreview(result);
      setMessage(result.ready ? '预检通过，可以提交迁移。' : `存在 ${result.diagnostics.filter((d) => d.level === 'error').length} 个 blocker。`);
    } catch (error) {
      setPreview(null);
      setMessage((error as RpcError).message ?? String(error));
    } finally {
      setBusy(false);
    }
  };

  const runCommit = async () => {
    if (!preview?.ready) return;
    setBusy(true);
    setMessage('');
    try {
      const result = await call<MigrationCommit>('project.migrate.commit', {
        path,
        token: preview.token,
        operation_id: operationId(),
        context: context(),
        defines: defines(),
      });
      setCommit(result);
      if (result.status === 'applied' || result.status === 'already-applied' || result.status === 'noop') {
        setMessage(result.status === 'applied' ? '迁移已提交，正在重新载入工程…' : `工程已是 v2（${result.status}）。`);
        await onMigrated();
      } else {
        setMessage(`迁移未提交（${result.status}）。`);
      }
    } catch (error) {
      setMessage((error as RpcError).message ?? String(error));
    } finally {
      setBusy(false);
    }
  };

  const diagnostics = commit?.diagnostics ?? preview?.diagnostics ?? [];
  const blockers = diagnostics.filter((item) => item.level === 'error');

  return (
    <div className="v2-page" data-id="migration-panel">
      <div className="v2-card">
        <h3>迁移到蓝图 v2</h3>
        <p className="v2-hint">
          迁移会读取当前 efw.json、源码与 Keil 构建上下文，生成 v2 候选模型与 layout.json。
          提交前先预览；blocker 未清零时服务端拒绝写入。
        </p>
        <div className="v2-grid">
          <label className="v2-field">
            <span>Context C 类型</span>
            <input data-id="migrate-context-type" value={cType} onChange={(e) => setCType(e.target.value)} placeholder="SensorContext" />
          </label>
          <label className="v2-field">
            <span>Context 头文件</span>
            <input data-id="migrate-context-header" value={cHeader} onChange={(e) => setCHeader(e.target.value)} placeholder="src/components.h" />
          </label>
          <label className="v2-field">
            <span>Accessor（仅 record 钩子）</span>
            <input data-id="migrate-context-accessor" value={accessor} onChange={(e) => setAccessor(e.target.value)} placeholder="RobotContext_Global" />
          </label>
          <label className="v2-field">
            <span>宏覆盖（每行 NAME=VALUE）</span>
            <textarea data-id="migrate-defines" rows={4} value={definesText} onChange={(e) => setDefinesText(e.target.value)} placeholder="USE_HAL_DRIVER=1" />
          </label>
        </div>
        <div className="v2-actions">
          <button className="btn" data-id="migrate-preview" disabled={busy} onClick={() => void runPreview()}>预览迁移</button>
          <button className="btn primary" data-id="migrate-commit" disabled={busy || !preview?.ready} onClick={() => void runCommit()}>提交迁移</button>
          {preview && <span className="v2-token" title={preview.token}>token {preview.token.slice(0, 12)}…</span>}
        </div>
        {message && <p className="v2-message" data-id="migrate-message">{message}</p>}
        {preview && (
          <p className="v2-counts" data-id="migrate-counts">
            components {preview.counts.components_in}→{preview.counts.components_out}，
            links {preview.counts.links_in}→{preview.counts.links_out}，
            types={preview.counts.types}，blockers={blockers.length}
          </p>
        )}
        {commit?.backup && <p className="v2-counts" data-id="migrate-backup">备份：{commit.backup}</p>}
        {diagnostics.length > 0 && (
          <div className="v2-diagnostics" data-id="migrate-diagnostics">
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
