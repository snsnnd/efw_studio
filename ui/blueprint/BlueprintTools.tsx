import type { BlueprintController } from '../hooks/useV2Blueprint';
import type { ArtifactRef, TargetInspect } from '../types';
import { BlueprintToolbar } from './BlueprintToolbar';
import { BlueprintPlanCard } from './BlueprintPlanCard';
import { BlueprintInitializationCard, BlueprintTaskPeriodCard } from './BlueprintScheduleCard';
import { BlueprintGenerationCard } from './BlueprintGenerationCard';
import { useGeneratedDiff } from './useGeneratedDiff';

function StatusChip({ id, report }: { id: string; report: TargetInspect['build'] }) {
  return <span className={`target-status target-status-${report.status}`} data-id={`target-status-${id}`}>
    {id}: {report.status}{report.provider ? ` · ${report.provider}` : ''}
  </span>;
}

function ArtifactList({ artifacts, title = '产物' }: { artifacts: ArtifactRef[]; title?: string }) {
  return <div className="artifact-list" data-id="target-artifacts">
    <h4>{title}</h4>
    {artifacts.map((artifact) => {
      const metadata = artifact.metadata ?? {};
      const hash = typeof metadata.sha256 === 'string' ? metadata.sha256 : '';
      const size = typeof metadata.size === 'number' ? `${metadata.size} B` : '未解析';
      return <div className="artifact-row" data-id={`artifact-${artifact.name}`} key={artifact.name}>
        <span className="artifact-name">{artifact.name}</span>
        <span>{artifact.role ?? artifact.kind}/{artifact.format ?? artifact.kind}</span>
        <span>{size}</span>
        {hash ? <code title={hash}>{hash.slice(0, 12)}…</code> : <span>无 hash</span>}
        <span title={artifact.paths.join('\n')}>{artifact.paths[0]}</span>
      </div>;
    })}
  </div>;
}

interface Props {
  path: string;
  blueprint: BlueprintController;
  buildRunning: boolean;
  onCheck: () => void;
  onPreview: () => void;
  onCommit: () => void;
  onBuild: () => void;
  artifacts: ArtifactRef[];
  artifactError: string | null;
  audit: Record<string, unknown> | null;
  releaseEligible: boolean | null;
  target: TargetInspect | null;
  targetLoading: boolean;
  targetError: string;
  onRefreshTarget: () => void;
}

export function BlueprintTools({ path, blueprint, buildRunning, onCheck, onPreview, onCommit, onBuild,
  artifacts, artifactError, audit, releaseEligible, target, targetLoading, targetError, onRefreshTarget }: Props) {
  const { checked, preview, commit, busy, checkStale, workflowMessage } = blueprint;
  const currentPreview = checkStale ? null : preview;
  const currentCommit = checkStale ? null : commit;
  const diffs = useGeneratedDiff(path, currentPreview);
  return (
    <div className="blueprint-tools" data-id="blueprint-tools">
      <div className="section-header">检查与构建</div>
      <p className="blueprint-sidebar-hint">未完成的草稿可正常保存；准备好后再检查或构建。</p>
      <BlueprintToolbar busy={busy || buildRunning} checked={checkStale ? null : checked} preview={currentPreview}
        onCheck={onCheck} onPreview={onPreview} onCommit={onCommit} />
      <button className="btn" data-id="v2-build" disabled={buildRunning || busy} onClick={onBuild}>构建工程 · F7</button>
      {workflowMessage && <p className="v2-message" data-id="v2-message" role="status">{workflowMessage}</p>}
      <section className="blueprint-tool-section target-status-section" aria-label="目标平台状态">
        <div className="section-row">
          <h3>目标平台</h3>
          <button className="btn" data-id="target-refresh" disabled={targetLoading} onClick={onRefreshTarget}>
            {targetLoading ? '检查中…' : '刷新状态'}
          </button>
        </div>
        {targetError && <p className="v2-hint error" data-id="target-error">{targetError}</p>}
        {target ? (
          <>
            <p className="v2-hint" data-id="target-identity">{String(target.target.id ?? target.backend)} · {target.backend}</p>
            <div className="target-status-grid">
              <StatusChip id="build" report={target.build} />
              <StatusChip id="flash" report={target.flash} />
              <StatusChip id="debug" report={target.debug} />
            </div>
            {target.artifacts.length > 0 && <ArtifactList artifacts={target.artifacts} />}
          </>
        ) : <p className="v2-hint">手动刷新后查看工具链、探针和产物状态。</p>}
        {artifacts.length > 0 && <ArtifactList artifacts={artifacts} title="本次构建产物" />}
        {audit && <p className={`v2-hint target-audit-${releaseEligible ? 'verified' : 'candidate'}`} data-id="build-audit-status">
          构建审计：{releaseEligible ? '已匹配受保护发布清单' : String(audit.status ?? 'candidate')}
        </p>}
        {artifactError && <p className="v2-hint error" data-id="artifact-error">{artifactError}</p>}
      </section>
      {checkStale && <p className="v2-hint" data-id="v2-check-stale">上次结果已过期，待重新检查。</p>}
      {!checked && <p className="v2-hint">尚未执行完整检查。</p>}
      <section className="blueprint-tool-section" aria-label="执行计划">
        <h3>执行计划</h3>
        {checked && !checkStale ? <BlueprintPlanCard checked={checked} /> : <p className="v2-hint">手动检查后显示。</p>}
      </section>
      <section className="blueprint-tool-section" aria-label="初始化顺序">
        <h3>初始化顺序</h3>
        {checked && !checkStale ? <BlueprintInitializationCard checked={checked} /> : <p className="v2-hint">手动检查后显示。</p>}
      </section>
      <section className="blueprint-tool-section" aria-label="任务周期">
        <h3>任务周期</h3>
        {checked && !checkStale ? <BlueprintTaskPeriodCard checked={checked} /> : <p className="v2-hint">手动检查后显示。</p>}
        {checked && !checkStale && (
          <p className="v2-hint">完整运行顺序会结合蓝图与源码展示；这里先给出初始化与周期。</p>
        )}
      </section>
      <section className="blueprint-tool-section" aria-label="生成清单">
        <h3>生成清单</h3>
        <BlueprintGenerationCard preview={currentPreview} commit={currentCommit} diffs={diffs} />
        {!currentPreview && <p className="v2-hint">预览只读；提交生成后才写入 generated/。</p>}
      </section>
      {checked?.input_fingerprint && <details className="blueprint-tool-section">
        <summary>检查详情</summary><code className="v2-token">{checked.input_fingerprint}</code>
      </details>}
    </div>
  );
}
