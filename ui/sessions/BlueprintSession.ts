import { newOperationId, type BlueprintApi, type BlueprintApplyResult, type BlueprintOperation, type BlueprintSaveRequest } from '../api/blueprintApi';
import { studioApi } from '../api/studioApi';
import type { BlueprintLayout, V2Check, V2Commit, V2LinkCheck, V2Preview } from '../types';
import { rpcMessage } from './saveQueue';

export interface BlueprintSnapshot {
  model: Record<string, unknown>;
  layout: BlueprintLayout;
}

export interface V2BlueprintSaved extends BlueprintSnapshot {
  modelRevision: string;
  layoutRevision: string;
}

export interface BlueprintSessionState extends BlueprintSnapshot {
  saving: boolean;
  dirty: boolean;
  saveError: string;
  message: string;
  canUndo: boolean;
  canRedo: boolean;
  editorResolved: Record<string, unknown> | null;
  resolving: boolean;
  resolveError: string;
  checked: V2Check | null;
  checkStale: boolean;
  preview: V2Preview | null;
  commit: V2Commit | null;
  busy: boolean;
  workflowMessage: string;
}

export interface BlueprintIdentity {
  projectEpoch: number;
  path: string;
  modelSequence: number;
  sourceSequence: number;
}

export interface BlueprintSessionOptions {
  path: string;
  model: Record<string, unknown>;
  layout: BlueprintLayout;
  modelRevision: string;
  layoutRevision: string;
  onSaved?: (next: V2BlueprintSaved) => void;
  api?: BlueprintApi;
}

interface PendingSave {
  snapshot: BlueprintSnapshot;
  sequence: number;
  projectEpoch: number;
  writeEpoch: number;
  path: string;
}

interface SaveAttempt {
  request: PendingSave;
  payload: BlueprintSaveRequest;
}

type WorkflowState = Pick<BlueprintSessionState, 'checked' | 'preview' | 'commit' | 'busy' | 'workflowMessage'>;

const HISTORY_LIMIT = 50;
const SAVE_DELAY = 1000;
const SAVE_MAX_WAIT = 5000;

function stableStringify(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableStringify).join(',')}]`;
  if (value && typeof value === 'object') {
    return `{${Object.keys(value as Record<string, unknown>).sort()
      .map((key) => `${JSON.stringify(key)}:${stableStringify((value as Record<string, unknown>)[key])}`)
      .join(',')}}`;
  }
  return JSON.stringify(value);
}

/** 显示名称只影响 Studio，不改变端口/执行/检查语义。 */
function sameModelSemantics(left: Record<string, unknown>, right: Record<string, unknown>): boolean {
  if (left === right) return true;
  const withoutLabels = (model: Record<string, unknown>) => ({
    ...model,
    components: Array.isArray(model.components)
      ? model.components.map((component) => {
        if (!component || typeof component !== 'object' || Array.isArray(component)) return component;
        const { label: _label, ...rest } = component as Record<string, unknown>;
        return rest;
      })
      : model.components,
  });
  return stableStringify(withoutLabels(left)) === stableStringify(withoutLabels(right));
}

function sameIdentity(left: BlueprintIdentity, right: BlueprintIdentity): boolean {
  return left.projectEpoch === right.projectEpoch
    && left.path === right.path
    && left.modelSequence === right.modelSequence
    && left.sourceSequence === right.sourceSequence;
}

export class BlueprintSession {
  readonly modelRef: { current: Record<string, unknown> };
  readonly layoutRef: { current: BlueprintLayout };
  readonly savingRef = { current: false };

  private readonly listeners = new Set<() => void>();
  private readonly api: BlueprintApi;
  private readonly history: { past: BlueprintSnapshot[]; future: BlueprintSnapshot[] } = { past: [], future: [] };
  private state: BlueprintSessionState;
  private path: string;
  private modelRevision: string;
  private layoutRevision: string;
  private onSaved?: (next: V2BlueprintSaved) => void;
  private scheduled: PendingSave | null = null;
  private pending: PendingSave | null = null;
  private retry: SaveAttempt | null = null;
  private activeSave: Promise<void> | null = null;
  private applyQueue: Promise<void> = Promise.resolve();
  private sequence = 0;
  private savedSequence = 0;
  private modelSequence = 0;
  private sourceSequence = 0;
  private saveError = '';
  private externalModelRevision: string;
  private externalLayoutRevision: string;
  private projectEpoch = 0;
  private writeEpoch = 0;
  private workflowRequest = 0;
  private resolveRequest = 0;
  private analysisIdentity: BlueprintIdentity | null = null;
  private previewIdentity: BlueprintIdentity | null = null;
  private editorResolved: Record<string, unknown> | null = null;
  private resolving = false;
  private resolveError = '';
  private saveTimer: ReturnType<typeof setTimeout> | null = null;
  private maxSaveTimer: ReturnType<typeof setTimeout> | null = null;
  private resolveTimer: ReturnType<typeof setTimeout> | null = null;
  private flashTimer: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;

  constructor(options: BlueprintSessionOptions) {
    this.path = options.path;
    this.modelRevision = options.modelRevision;
    this.layoutRevision = options.layoutRevision;
    this.externalModelRevision = options.modelRevision;
    this.externalLayoutRevision = options.layoutRevision;
    this.onSaved = options.onSaved;
    this.api = options.api ?? studioApi.blueprint;
    this.modelRef = { current: options.model };
    this.layoutRef = { current: options.layout };
    this.state = this.makeState('');
  }

  getSnapshot = (): BlueprintSessionState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  setOnSaved = (onSaved?: (next: V2BlueprintSaved) => void): void => {
    this.onSaved = onSaved;
  };

  updateExternal = (options: {
    path: string;
    model: Record<string, unknown>;
    layout: BlueprintLayout;
    modelRevision: string;
    layoutRevision: string;
  }): boolean => {
    if (this.disposed) return false;
    const pathChanged = this.path !== options.path;
    if (!pathChanged
      && this.externalModelRevision === options.modelRevision
      && this.externalLayoutRevision === options.layoutRevision) return false;
    this.externalModelRevision = options.modelRevision;
    this.externalLayoutRevision = options.layoutRevision;
    if (!pathChanged && this.modelRevision === options.modelRevision && this.layoutRevision === options.layoutRevision) return false;

    const modelChanged = pathChanged || !sameModelSemantics(this.modelRef.current, options.model);
    this.writeEpoch += 1;
    this.clearSaveTimers();
    this.scheduled = null;
    this.pending = null;
    this.retry = null;
    if (!pathChanged && (this.sequence !== this.savedSequence || this.savingRef.current)) {
      this.savedSequence = -1;
      this.saveError = '磁盘蓝图已变化；本地草稿已保留，未采用外部版本。';
      if (modelChanged) {
        this.invalidateSemantic();
        this.scheduleResolve();
      }
      this.publish();
      return false;
    }

    if (pathChanged) {
      this.projectEpoch += 1;
      this.analysisIdentity = null;
      this.previewIdentity = null;
      this.editorResolved = null;
      this.state = this.makeState('', { checked: null, preview: null, commit: null, busy: false, workflowMessage: '' });
    }
    this.path = options.path;
    this.modelRevision = options.modelRevision;
    this.layoutRevision = options.layoutRevision;
    this.modelRef.current = options.model;
    this.layoutRef.current = options.layout;
    this.history.past = [];
    this.history.future = [];
    this.sequence += 1;
    this.savedSequence = this.sequence;
    this.saveError = '';
    if (modelChanged) {
      this.invalidateSemantic();
      this.scheduleResolve();
    }
    this.publish();
    return true;
  };

  flash = (message: string): void => {
    if (this.disposed) return;
    if (this.flashTimer !== null) clearTimeout(this.flashTimer);
    this.state = this.makeState(message);
    this.publish();
    this.flashTimer = setTimeout(() => {
      this.flashTimer = null;
      if (!this.disposed && this.state.message === message) {
        this.state = this.makeState('');
        this.publish();
      }
    }, 3200);
  };

  resolveEditor = async (): Promise<void> => {
    if (this.disposed) return;
    if (this.resolveTimer !== null) clearTimeout(this.resolveTimer);
    this.resolveTimer = null;
    const identity = this.identity();
    const request = ++this.resolveRequest;
    const model = this.modelRef.current;
    this.resolving = true;
    this.resolveError = '';
    this.publish();
    try {
      const result = await this.api.resolve(identity.path, model);
      if (!this.isResolveCurrent(identity, request)) return;
      this.editorResolved = result.resolved;
    } catch (error) {
      if (!this.isResolveCurrent(identity, request)) return;
      this.editorResolved = null;
      this.resolveError = `端口解析失败：${rpcMessage(error)}`;
    } finally {
      if (this.isResolveCurrent(identity, request)) {
        this.resolving = false;
        this.publish();
      }
    }
  };

  refreshSources = (): void => {
    if (this.disposed) return;
    this.sourceSequence += 1;
    this.invalidateWorkflow();
    this.publish();
  };

  runCheck = async (): Promise<void> => {
    if (this.disposed) return;
    const identity = this.identity();
    const requestId = ++this.workflowRequest;
    this.analysisIdentity = null;
    this.previewIdentity = null;
    this.state = this.makeState(this.state.message, { preview: null, commit: null, busy: true, workflowMessage: '' });
    this.publish();
    if (!await this.prepareWorkflow(identity, requestId)) return;
    try {
      const result = await this.api.check(identity.path);
      if (!this.isWorkflowCurrent(identity, requestId)) return;
      this.analysisIdentity = identity;
      this.state = this.makeState(this.state.message, {
        checked: result, busy: false,
        workflowMessage: result.ok ? '检查通过。' : '检查未通过，请查看诊断。',
      });
      this.publish();
    } catch (error) {
      if (!this.isWorkflowCurrent(identity, requestId)) return;
      this.state = this.makeState(this.state.message, { busy: false, workflowMessage: rpcMessage(error) });
      this.publish();
    }
  };

  runPreview = async (): Promise<V2Preview | null> => {
    if (this.disposed || !this.state.checked?.ok || !this.analysisIdentity) return null;
    const identity = this.identity();
    if (!sameIdentity(identity, this.analysisIdentity)) return null;
    const requestId = ++this.workflowRequest;
    this.previewIdentity = null;
    this.state = this.makeState(this.state.message, { preview: null, commit: null, busy: true, workflowMessage: '' });
    this.publish();
    if (!await this.prepareWorkflow(identity, requestId)) return null;
    try {
      const result = await this.api.preview(identity.path);
      if (!this.isWorkflowCurrent(identity, requestId)) return null;
      this.previewIdentity = identity;
      this.state = this.makeState(this.state.message, {
        preview: result, busy: false,
        workflowMessage: result.ok ? '预览已生成，请确认文件后提交。' : '生成检查未通过。',
      });
      this.publish();
      return result;
    } catch (error) {
      if (!this.isWorkflowCurrent(identity, requestId)) return null;
      this.state = this.makeState(this.state.message, { busy: false, workflowMessage: rpcMessage(error) });
      this.publish();
      return null;
    }
  };

  runCommit = async (): Promise<V2Commit | null> => {
    const preview = this.state.preview;
    if (this.disposed || !preview?.ok || !preview.token || !this.previewIdentity) return null;
    const identity = this.identity();
    if (!sameIdentity(identity, this.previewIdentity)) return null;
    const requestId = ++this.workflowRequest;
    this.state = this.makeState(this.state.message, { commit: null, busy: true, workflowMessage: '' });
    this.publish();
    if (!await this.prepareWorkflow(identity, requestId)) return null;
    try {
      const result = await this.api.commit(identity.path, preview.token);
      if (!this.isWorkflowCurrent(identity, requestId)) return null;
      this.state = this.makeState(this.state.message, {
        commit: result, busy: false,
        workflowMessage: result.ok ? '生成物已提交。' : (result.diagnostics[0]?.message ?? '生成提交失败。'),
      });
      this.publish();
      return result;
    } catch (error) {
      if (!this.isWorkflowCurrent(identity, requestId)) return null;
      this.state = this.makeState(this.state.message, { busy: false, workflowMessage: rpcMessage(error) });
      this.publish();
      return null;
    }
  };

  checkConnection = async (request: Record<string, unknown>): Promise<V2LinkCheck | null> => {
    if (this.disposed) return null;
    const identity = this.identity();
    const current = () => !this.disposed && identity.projectEpoch === this.projectEpoch
      && identity.path === this.path && identity.modelSequence === this.modelSequence;
    try {
      const result = await this.api.connectionCheck(request);
      return current() ? result : null;
    } catch (error) {
      if (current()) this.flash(`连线校验失败：${rpcMessage(error)}`);
      return null;
    }
  };

  apply = (next: BlueprintSnapshot, options: { history?: boolean; persist?: boolean } = {}): void => {
    if (this.disposed || (next.model === this.modelRef.current && next.layout === this.layoutRef.current)) return;
    const { history = true, persist = true } = options;
    if (history) this.record({ model: this.modelRef.current, layout: this.layoutRef.current });
    this.adoptDraft(next);
    if (persist) this.scheduleSave(next);
  };

  /**
   * Apply a server-owned semantic operation. UI remains optimistic only after
   * the Service returns the canonical model/layout, so CLI and UI share the
   * same defaults, cascade rules and revision checks.
   */
  applyOperations = (operations: BlueprintOperation[]): Promise<BlueprintApplyResult | null> => {
    const task = this.applyQueue.then(() => this.applyOperationsNow(operations));
    this.applyQueue = task.then(() => undefined, () => undefined);
    return task;
  };

  private async applyOperationsNow(operations: BlueprintOperation[]): Promise<BlueprintApplyResult | null> {
    if (this.disposed) return null;
    const identity = this.identity();
    try {
      const result = await this.api.apply({
        path: identity.path,
        operation_id: newOperationId('apply'),
        operations,
        revisions: { model: this.modelRevision, layout: this.layoutRevision },
      });
      if (this.disposed || !sameIdentity(identity, this.identity())) return null;
      this.apply({ model: result.model, layout: result.layout }, { history: true, persist: false });
      this.modelRevision = result.revisions['efw.json'] ?? this.modelRevision;
      this.layoutRevision = result.revisions['layout.json'] ?? this.layoutRevision;
      this.savedSequence = this.sequence;
      this.saveError = '';
      this.onSaved?.({
        model: result.model,
        layout: result.layout,
        modelRevision: this.modelRevision,
        layoutRevision: this.layoutRevision,
      });
      this.publish();
      return result;
    } catch (error) {
      if (!this.disposed && sameIdentity(identity, this.identity())) {
        this.flash(`蓝图操作失败：${rpcMessage(error)}`);
      }
      return null;
    }
  };

  setLayoutLive = (layout: BlueprintLayout): void => {
    if (this.disposed || layout === this.layoutRef.current) return;
    this.layoutRef.current = layout;
    this.sequence += 1;
    this.publish();
  };

  commitLayout = (before: BlueprintLayout): void => {
    if (this.disposed || before === this.layoutRef.current) return;
    this.record({ model: this.modelRef.current, layout: before });
    this.scheduleSave({ model: this.modelRef.current, layout: this.layoutRef.current });
    this.publish();
  };

  persist = async (snapshot: BlueprintSnapshot): Promise<void> => {
    if (this.disposed) return;
    this.clearSaveTimers();
    this.scheduled = null;
    this.pending = this.captureSave(snapshot);
    this.saveError = '';
    await this.startSaving();
  };

  flushSave = async (): Promise<boolean> => {
    if (this.disposed || this.saveError) return false;
    const epoch = this.projectEpoch;
    const writeEpoch = this.writeEpoch;
    this.clearSaveTimers();
    this.scheduled = null;
    if (this.sequence !== this.savedSequence) {
      this.pending = this.captureSave({ model: this.modelRef.current, layout: this.layoutRef.current });
    }
    await this.startSaving();
    return !this.disposed && epoch === this.projectEpoch && writeEpoch === this.writeEpoch
      && !this.saveError && this.sequence === this.savedSequence;
  };

  undo = (): void => {
    if (this.disposed) return;
    const previous = this.history.past.pop();
    if (!previous) return;
    this.history.future = [{ model: this.modelRef.current, layout: this.layoutRef.current }, ...this.history.future].slice(0, HISTORY_LIMIT);
    this.adoptDraft(previous);
    this.scheduleSave(previous);
  };

  redo = (): void => {
    if (this.disposed) return;
    const next = this.history.future.shift();
    if (!next) return;
    this.history.past = [...this.history.past, { model: this.modelRef.current, layout: this.layoutRef.current }].slice(-HISTORY_LIMIT);
    this.adoptDraft(next);
    this.scheduleSave(next);
  };

  dispose = (): void => {
    this.disposed = true;
    this.projectEpoch += 1;
    this.writeEpoch += 1;
    this.workflowRequest += 1;
    this.resolveRequest += 1;
    this.clearSaveTimers();
    if (this.resolveTimer !== null) clearTimeout(this.resolveTimer);
    if (this.flashTimer !== null) clearTimeout(this.flashTimer);
    this.resolveTimer = null;
    this.flashTimer = null;
    this.scheduled = null;
    this.pending = null;
    this.retry = null;
    this.listeners.clear();
  };

  private adoptDraft(next: BlueprintSnapshot): void {
    const modelChanged = !sameModelSemantics(this.modelRef.current, next.model);
    this.modelRef.current = next.model;
    this.layoutRef.current = next.layout;
    this.sequence += 1;
    if (modelChanged) {
      this.invalidateSemantic();
      this.scheduleResolve();
    }
    this.publish();
  }

  private scheduleResolve(): void {
    this.resolveRequest += 1;
    if (this.resolveTimer !== null) clearTimeout(this.resolveTimer);
    this.resolving = true;
    this.resolveTimer = setTimeout(() => {
      this.resolveTimer = null;
      void this.resolveEditor();
    }, 150);
  }

  private scheduleSave(snapshot: BlueprintSnapshot): void {
    this.scheduled = this.captureSave(snapshot);
    if (this.saveError) return;
    if (this.saveTimer !== null) clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(this.submitScheduled, SAVE_DELAY);
    if (this.maxSaveTimer === null) this.maxSaveTimer = setTimeout(this.submitScheduled, SAVE_MAX_WAIT);
  }

  private submitScheduled = (): void => {
    this.clearSaveTimers();
    const scheduled = this.scheduled;
    this.scheduled = null;
    if (!scheduled || !this.isSaveCurrent(scheduled) || this.saveError) return;
    this.pending = scheduled;
    void this.startSaving();
  };

  private clearSaveTimers(): void {
    if (this.saveTimer !== null) clearTimeout(this.saveTimer);
    if (this.maxSaveTimer !== null) clearTimeout(this.maxSaveTimer);
    this.saveTimer = null;
    this.maxSaveTimer = null;
  }

  private captureSave(snapshot: BlueprintSnapshot): PendingSave {
    return { snapshot, sequence: this.sequence, path: this.path, projectEpoch: this.projectEpoch, writeEpoch: this.writeEpoch };
  }

  private startSaving(): Promise<void> {
    if (this.activeSave) return this.activeSave;
    if (this.disposed || this.saveError || (!this.pending && !this.retry)) return Promise.resolve();
    this.activeSave = Promise.resolve().then(() => this.drainSaves());
    this.savingRef.current = true;
    this.publish();
    return this.activeSave;
  }

  private async drainSaves(): Promise<void> {
    try {
      while (!this.disposed && (this.retry || this.pending)) {
        let attempt = this.retry;
        if (!attempt) {
          const request = this.pending!;
          this.pending = null;
          if (!this.isSaveCurrent(request) || request.sequence <= this.savedSequence) continue;
          attempt = {
            request,
            payload: {
              path: request.path, operation_id: newOperationId('save'),
              model: request.snapshot.model, layout: request.snapshot.layout,
              revisions: { model: this.modelRevision, layout: this.layoutRevision },
            },
          };
        }
        if (!this.isSaveCurrent(attempt.request)) {
          this.retry = null;
          continue;
        }
        try {
          const result = await this.api.save(attempt.payload);
          if (!this.isSaveCurrent(attempt.request)) continue;
          this.retry = null;
          this.modelRevision = result.revisions['efw.json'] ?? this.modelRevision;
          this.layoutRevision = result.revisions['layout.json'] ?? this.layoutRevision;
          this.savedSequence = attempt.request.sequence;
          this.saveError = '';
          if (this.sequence === attempt.request.sequence) {
            this.onSaved?.({
              ...attempt.request.snapshot,
              modelRevision: this.modelRevision,
              layoutRevision: this.layoutRevision,
            });
          }
          this.publish();
        } catch (error) {
          if (this.isSaveCurrent(attempt.request)) {
            this.retry = attempt;
            this.saveError = `保存失败：${rpcMessage(error)}`;
            this.clearSaveTimers();
          }
          break;
        }
      }
    } finally {
      this.savingRef.current = false;
      this.activeSave = null;
      this.publish();
    }
  }

  private async prepareWorkflow(identity: BlueprintIdentity, request: number): Promise<boolean> {
    const saved = await this.flushSave();
    if (!this.isWorkflowCurrent(identity, request)) return false;
    if (saved) return true;
    this.state = this.makeState(this.state.message, {
      busy: false, workflowMessage: this.saveError || '草稿尚未保存，请保存后重新执行。',
    });
    this.publish();
    return false;
  }

  private identity(): BlueprintIdentity {
    return { projectEpoch: this.projectEpoch, path: this.path, modelSequence: this.modelSequence, sourceSequence: this.sourceSequence };
  }

  private isResolveCurrent(identity: BlueprintIdentity, request: number): boolean {
    return !this.disposed && identity.projectEpoch === this.projectEpoch && identity.path === this.path
      && identity.modelSequence === this.modelSequence && request === this.resolveRequest;
  }

  private isWorkflowCurrent(identity: BlueprintIdentity, request: number): boolean {
    return !this.disposed && sameIdentity(identity, this.identity()) && request === this.workflowRequest;
  }

  private isSaveCurrent(request: PendingSave): boolean {
    return !this.disposed && request.projectEpoch === this.projectEpoch && request.writeEpoch === this.writeEpoch && request.path === this.path;
  }

  private invalidateSemantic(): void {
    this.modelSequence += 1;
    this.invalidateWorkflow();
  }

  private invalidateWorkflow(): void {
    this.workflowRequest += 1;
    this.analysisIdentity = null;
    this.previewIdentity = null;
    this.state = this.makeState(this.state.message, {
      preview: null, commit: null, busy: false,
      workflowMessage: this.state.busy ? '内容已更改，请重新执行操作。' : this.state.checked ? '内容已更改，待重新检查。' : '',
    });
  }

  private record(snapshot: BlueprintSnapshot): void {
    this.history.past = [...this.history.past, snapshot].slice(-HISTORY_LIMIT);
    this.history.future = [];
  }

  private makeState(message: string, overrides: Partial<WorkflowState> = {}): BlueprintSessionState {
    const current = this.state as BlueprintSessionState | undefined;
    const checked = Object.prototype.hasOwnProperty.call(overrides, 'checked') ? overrides.checked! : (current?.checked ?? null);
    return {
      model: this.modelRef.current, layout: this.layoutRef.current,
      saving: this.savingRef.current, dirty: this.sequence !== this.savedSequence,
      saveError: this.saveError, message,
      canUndo: this.history.past.length > 0, canRedo: this.history.future.length > 0,
      editorResolved: this.editorResolved, resolving: this.resolving, resolveError: this.resolveError,
      checked, checkStale: !!checked && (!this.analysisIdentity || !sameIdentity(this.analysisIdentity, this.identity())),
      preview: Object.prototype.hasOwnProperty.call(overrides, 'preview') ? overrides.preview! : (current?.preview ?? null),
      commit: Object.prototype.hasOwnProperty.call(overrides, 'commit') ? overrides.commit! : (current?.commit ?? null),
      busy: Object.prototype.hasOwnProperty.call(overrides, 'busy') ? overrides.busy! : (current?.busy ?? false),
      workflowMessage: Object.prototype.hasOwnProperty.call(overrides, 'workflowMessage') ? overrides.workflowMessage! : (current?.workflowMessage ?? ''),
    };
  }

  private publish(): void {
    this.state = this.makeState(this.state.message);
    for (const listener of this.listeners) listener();
  }
}
