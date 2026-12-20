import { useEffect, useMemo, useSyncExternalStore } from 'react';
import { studioApi } from '../api/studioApi';
import type { BuildApi, BuildEvent } from '../api/buildApi';
import type { ArtifactRef, BuildDiagnostic, Diagnostic } from '../types';
import { rpcMessage } from './saveQueue';

export interface BuildSessionState {
  diagnostics: Diagnostic[];
  artifacts: ArtifactRef[];
  artifactError: string | null;
  audit: Record<string, unknown> | null;
  releaseEligible: boolean | null;
  running: boolean;
  session: string | null;
  stage: string | null;
  startedAt: number | null;
}

const IDLE: BuildSessionState = {
  diagnostics: [],
  artifacts: [],
  artifactError: null,
  audit: null,
  releaseEligible: null,
  running: false,
  session: null,
  stage: null,
  startedAt: null,
};

export interface BuildSessionOptions {
  path: string;
  onLog?: (message: string, error?: boolean) => void;
  onReload?: () => void;
  api?: BuildApi;
}

/** Filters build/index events by project and build session before publishing UI state. */
export class BuildSession {
  private readonly listeners = new Set<() => void>();
  private readonly api: BuildApi;
  private readonly onLog?: (message: string, error?: boolean) => void;
  private readonly onReload?: () => void;
  private unsubscribe: (() => void) | null = null;
  private path: string;
  private epoch = 0;
  private state: BuildSessionState = IDLE;
  private disposed = false;

  constructor(options: BuildSessionOptions) {
    this.path = normalizePath(options.path);
    this.api = options.api ?? studioApi.build;
    this.onLog = options.onLog;
    this.onReload = options.onReload;
    this.unsubscribe = this.api.onEvent((event) => this.handleEvent(event));
  }

  getSnapshot = (): BuildSessionState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  updatePath = (path: string): void => {
    const normalized = normalizePath(path);
    if (normalized === this.path) return;
    this.path = normalized;
    this.epoch += 1;
    this.state = IDLE;
    this.publish();
  };

  reset = (): void => {
    if (this.disposed) return;
    this.epoch += 1;
    this.state = IDLE;
    this.publish();
  };

  run = async (isFresh: () => boolean = () => true): Promise<void> => {
    if (this.disposed) return;
    const epoch = this.epoch;
    const path = this.path;
    this.state = { ...this.state, running: true, stage: '准备', startedAt: Date.now() };
    this.publish();
    try {
      const report = await this.api.doctor(path);
      if (!this.isCurrent(epoch, path)) return;
      if (!isFresh()) {
        this.state = { ...this.state, running: false, stage: null, startedAt: null };
        this.onLog?.('编辑内容已变化，本次构建已取消，请重新执行。');
        this.publish();
        return;
      }
      const interesting = report.checks.filter((item) => item.status === 'error' || item.status === 'warning');
      this.onLog?.(`构建体检：${report.platform.kind}/${report.platform.backend} · ${report.ok ? '无阻塞' : '存在阻塞'}`);
      for (const item of interesting.slice(0, 12)) {
        this.onLog?.(`${item.id}：${item.message}${item.hint ? `（${item.hint}）` : ''}`, item.status === 'error');
      }
      if (!report.ok) {
        this.state = { ...this.state, running: false, stage: null, startedAt: null };
        this.publish();
        return;
      }
      const buildProvider = report.target?.providers?.build;
      const studioBuilds = (buildProvider?.operations ?? []).includes('build');
      if (!studioBuilds) {
        this.onLog?.(`该工程由外部工具链（${buildProvider?.id ?? report.platform.backend}）构建；Studio 只做只读预检。`, true);
        this.state = { ...this.state, running: false, stage: null, startedAt: null };
        this.publish();
        return;
      }
      const started = await this.api.run(path);
      if (!this.isCurrent(epoch, path)) return;
      if (!this.state.session) {
        this.state = { ...this.state, session: started.session };
        this.publish();
      }
    } catch (error) {
      if (!this.isCurrent(epoch, path)) return;
      this.onLog?.(`构建启动失败：${rpcMessage(error)}`, true);
      this.state = { ...this.state, running: false, stage: null, startedAt: null };
      this.publish();
    }
  };

  dispose = (): void => {
    this.disposed = true;
    this.epoch += 1;
    this.unsubscribe?.();
    this.unsubscribe = null;
    this.listeners.clear();
  };

  private handleEvent(event: BuildEvent): void {
    if (this.disposed) return;
    if (event.event === 'build.start') {
      if (!sameProjectPath(event.path, this.path)) return;
      this.state = {
        diagnostics: [],
        artifacts: [],
        artifactError: null,
        audit: null,
        releaseEligible: null,
        running: true,
        session: typeof event.session === 'string' ? event.session : null,
        stage: null,
        startedAt: Date.now(),
      };
      this.onLog?.('构建开始…');
      this.publish();
      return;
    }
    if (event.event === 'build.log' || event.event === 'build.stage' || event.event === 'build.diagnostics' || event.event === 'build.audit' || event.event === 'build.audit-error' || event.event === 'build.done' || event.event === 'build.artifact-error') {
      if (!this.state.session || event.session !== this.state.session) return;
    }
    if (event.event === 'build.log') {
      this.onLog?.(String(event.text ?? ''));
    } else if (event.event === 'build.stage') {
      if (event.stage) {
        this.state = { ...this.state, stage: String(event.stage) };
        this.publish();
        this.onLog?.(`构建阶段：${String(event.stage)}`);
      }
    } else if (event.event === 'build.diagnostics') {
      const diagnostics = toDiagnostics(event.diagnostics);
      const artifacts = toArtifacts(event.artifacts);
      this.state = {
        ...this.state,
        diagnostics,
        ...(artifacts ? { artifacts, artifactError: null } : {}),
      };
      this.publish();
      const summary = (event.summary ?? {}) as { errors?: number; warnings?: number };
      if (diagnostics.length) this.onLog?.(`构建诊断：${summary.errors ?? 0} error / ${summary.warnings ?? 0} warning`, (summary.errors ?? 0) > 0);
    } else if (event.event === 'build.audit') {
      const audit = event.audit && typeof event.audit === 'object'
        ? event.audit as Record<string, unknown> : event as Record<string, unknown>;
      this.state = {
        ...this.state,
        audit,
        releaseEligible: event.release_eligible === true || event.status === 'verified',
      };
      this.publish();
    } else if (event.event === 'build.audit-error') {
      this.state = { ...this.state, audit: { ok: false, status: 'audit-failed', message: String(event.message ?? '构建审计失败') }, releaseEligible: false };
      this.onLog?.(`构建审计失败：${String(event.message ?? '未知错误')}`, true);
      this.publish();
    } else if (event.event === 'build.artifact-error') {
      const message = String(event.message ?? '构建产物解析失败');
      this.state = { ...this.state, artifactError: message };
      this.onLog?.(`构建产物解析失败：${message}`, true);
      this.publish();
    } else if (event.event === 'build.done') {
      const diagnostics = Array.isArray(event.diagnostics) ? toDiagnostics(event.diagnostics) : this.state.diagnostics;
      const artifacts = toArtifacts(event.artifacts) ?? this.state.artifacts;
      const audit = event.audit && typeof event.audit === 'object'
        ? event.audit as Record<string, unknown> : this.state.audit;
      const releaseEligible = typeof event.release_eligible === 'boolean'
        ? event.release_eligible : this.state.releaseEligible;
      const duration = typeof event.duration_ms === 'number' ? `（${event.duration_ms} ms）` : '';
      this.onLog?.(String(event.code) === '0' || event.ok ? `构建成功${duration}。` : `构建失败（exit ${event.code}）${duration}。`, !event.ok);
      this.state = {
        diagnostics,
        artifacts,
        artifactError: this.state.artifactError,
        audit,
        releaseEligible,
        running: false,
        session: null,
        stage: null,
        startedAt: null,
      };
      this.publish();
    } else if (event.event === 'index.start' && sameProjectPath(event.path, this.path)) {
      this.onLog?.('源码索引更新中…');
    } else if (event.event === 'index.updated' && sameProjectPath(event.path, this.path)) {
      this.onLog?.(`源码索引已更新：${String(event.files ?? 0)} 个文件。`);
      this.onReload?.();
    } else if (event.event === 'index.error' && sameProjectPath(event.path, this.path)) {
      this.onLog?.(`源码索引失败：${String(event.message ?? '未知错误')}`, true);
    }
  }

  private isCurrent(epoch: number, path: string): boolean {
    return !this.disposed && this.epoch === epoch && this.path === path;
  }

  private publish(): void {
    for (const listener of this.listeners) listener();
  }
}

function normalizePath(value: unknown): string {
  if (typeof value !== 'string') return '';
  const normalized = value.replace(/\\/g, '/').replace(/\/+$/, '');
  return /^[A-Za-z]:\//.test(normalized) || normalized.startsWith('//')
    ? normalized.toLowerCase()
    : normalized;
}

function sameProjectPath(value: unknown, expected: string): boolean {
  return normalizePath(value) === expected;
}

function toArtifacts(value: unknown): ArtifactRef[] | null {
  if (!Array.isArray(value)) return null;
  return value.flatMap((item): ArtifactRef[] => {
    if (!item || typeof item !== 'object') return [];
    const record = item as Record<string, unknown>;
    if (typeof record.name !== 'string' || typeof record.kind !== 'string' || !Array.isArray(record.paths)) return [];
    const paths = record.paths.filter((path): path is string => typeof path === 'string');
    if (!paths.length) return [];
    const metadata = record.metadata && typeof record.metadata === 'object'
      ? record.metadata as ArtifactRef['metadata'] : undefined;
    return [{
      name: record.name,
      kind: record.kind,
      paths,
      required: record.required !== false,
      ...(typeof record.format === 'string' ? { format: record.format } : {}),
      ...(typeof record.role === 'string' ? { role: record.role } : {}),
      ...(metadata ? { metadata } : {}),
    }];
  });
}

function toDiagnostics(value: unknown): Diagnostic[] {
  if (!Array.isArray(value)) return [];
  return value.map((item) => item as BuildDiagnostic).map((item) => ({
    level: item.severity === 'warning' ? 'warn' : item.severity === 'info' ? 'info' : 'error',
    at: item.file ? `${item.file}${item.line ? `:${item.line}` : ''}` : (item.code ?? item.source),
    message: item.message,
    hint: item.raw,
    file: item.file || undefined,
    line: item.line ?? undefined,
  }));
}

export function useBuildSession(options: BuildSessionOptions): BuildSessionState & Pick<BuildSession, 'run' | 'reset'> {
  const session = useMemo(() => new BuildSession(options), [options.path]);
  useEffect(() => () => session.dispose(), [session]);
  useEffect(() => { session.updatePath(options.path); }, [options.path, session]);
  const state = useSyncExternalStore(session.subscribe, session.getSnapshot, session.getSnapshot);
  return { ...state, run: session.run, reset: session.reset };
}
