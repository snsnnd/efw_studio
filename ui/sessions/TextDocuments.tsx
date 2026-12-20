import { useEffect, useMemo, useSyncExternalStore } from 'react';
import { studioApi } from '../api/studioApi';
import { RpcError } from '../rpc';
import type { FileApi } from '../api/fileApi';
import { mergeSavedDraft, type DraftState } from '../drafts';
import { rpcMessage, SaveQueue } from './saveQueue';

export type Draft = DraftState;

export function isReadOnlyDocument(name: string): boolean {
  const parts: string[] = [];
  for (const part of name.replace(/\\/g, '/').toLowerCase().split('/')) {
    if (!part || part === '.') continue;
    if (part === '..' && parts.length && parts.at(-1) !== '..') parts.pop();
    else parts.push(part);
  }
  const normalized = parts.join('/');
  return normalized === 'efw.json' || normalized === 'layout.json'
    || normalized === 'generated' || normalized.startsWith('generated/');
}

export interface DocumentConflict {
  name: string;
  message: string;
}

export interface TextDocumentsState {
  path: string;
  files: string[];
  directories: string[];
  tabs: string[];
  active: string | null;
  drafts: Record<string, Draft>;
  conflict: DocumentConflict | null;
}

export interface TextDocumentsOptions {
  path: string;
  files: string[];
  directories: string[];
  api?: FileApi;
  onLog?: (message: string, error?: boolean) => void;
  onSaveError?: () => void;
}

/** Owns source tabs, drafts and serialized file writes for one project. */
export class TextDocuments {
  private readonly listeners = new Set<() => void>();
  private readonly queue = new SaveQueue();
  private readonly api: FileApi;
  private readonly onLog?: (message: string, error?: boolean) => void;
  private readonly onSaveError?: () => void;
  private epoch = 0;
  private reloadRequest = 0;
  private editSequence = 0;
  private disposed = false;
  private state: TextDocumentsState;

  constructor(options: TextDocumentsOptions) {
    this.api = options.api ?? studioApi.file;
    this.onLog = options.onLog;
    this.onSaveError = options.onSaveError;
    this.state = {
      path: options.path,
      files: [...options.files],
      directories: [...options.directories],
      tabs: [],
      active: null,
      drafts: {},
      conflict: null,
    };
  }

  getSnapshot = (): TextDocumentsState => this.state;
  getEditSequence = (): number => this.editSequence;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  replaceProject = (path: string, files: string[], directories: string[]): void => {
    if (path === this.state.path) {
      this.setCatalog(files, directories);
      return;
    }
    this.epoch += 1;
    this.state = {
      path,
      files: [...files],
      directories: [...directories],
      tabs: [],
      active: null,
      drafts: {},
      conflict: null,
    };
    this.publish();
  };

  setCatalog = (files: string[], directories: string[]): void => {
    const nextFiles = [...files];
    const nextDirectories = [...directories];
    if (sameList(this.state.files, nextFiles) && sameList(this.state.directories, nextDirectories)) return;
    this.state = { ...this.state, files: nextFiles, directories: nextDirectories };
    this.publish();
  };

  open = async (name: string): Promise<boolean> => {
    if (this.disposed) return false;
    if (this.state.tabs.includes(name)) {
      this.state = { ...this.state, active: name };
      this.publish();
      return true;
    }
    const epoch = this.epoch;
    const path = this.state.path;
    try {
      const data = await this.api.read(path, name);
      if (!this.isCurrent(epoch, path)) return false;
      this.state = {
        ...this.state,
        tabs: this.state.tabs.includes(name) ? this.state.tabs : [...this.state.tabs, name],
        active: name,
        drafts: { ...this.state.drafts, [name]: { content: data.content, rev: data.revision, dirty: false } },
      };
      this.publish();
      return true;
    } catch (error) {
      if (this.isCurrent(epoch, path)) this.onLog?.(`打开失败 ${name}：${rpcMessage(error)}`, true);
      return false;
    }
  };

  patch = (name: string, patch: Partial<Draft>): void => {
    if (isReadOnlyDocument(name)) return;
    const current = this.state.drafts[name];
    if (!current) return;
    if (patch.content !== undefined && patch.content !== current.content) this.editSequence += 1;
    this.state = { ...this.state, drafts: { ...this.state.drafts, [name]: { ...current, ...patch } } };
    this.publish();
  };

  create = (name: string, content: string): void => {
    if (isReadOnlyDocument(name)) return;
    if (this.state.tabs.includes(name)) {
      this.state = { ...this.state, active: name };
    } else {
      this.editSequence += 1;
      this.state = {
        ...this.state,
        tabs: [...this.state.tabs, name],
        active: name,
        drafts: { ...this.state.drafts, [name]: { content, rev: '', dirty: true } },
      };
    }
    this.publish();
  };

  activate = (name: string): void => {
    if (!this.state.tabs.includes(name) || this.state.active === name) return;
    this.state = { ...this.state, active: name };
    this.publish();
  };

  close = (name: string): void => {
    const index = this.state.tabs.indexOf(name);
    if (index < 0) {
      if (this.state.conflict?.name === name) this.dismissConflict();
      return;
    }
    if (this.state.drafts[name]?.dirty) this.editSequence += 1;
    const tabs = this.state.tabs.filter((item) => item !== name);
    const drafts = { ...this.state.drafts };
    delete drafts[name];
    this.state = {
      ...this.state,
      tabs,
      active: this.state.active === name ? (tabs[Math.min(index, tabs.length - 1)] ?? null) : this.state.active,
      drafts,
      conflict: this.state.conflict?.name === name ? null : this.state.conflict,
    };
    this.publish();
  };

  dismissConflict = (): void => {
    if (!this.state.conflict) return;
    this.state = { ...this.state, conflict: null };
    this.publish();
  };

  reloadConflict = async (): Promise<void> => {
    const conflict = this.state.conflict;
    if (!conflict || this.disposed) return;
    const draft = this.state.drafts[conflict.name];
    if (!draft || !this.state.tabs.includes(conflict.name)) return;
    const epoch = this.epoch;
    const path = this.state.path;
    const request = ++this.reloadRequest;
    const isFresh = (): boolean => this.isCurrent(epoch, path)
      && this.reloadRequest === request
      && this.state.conflict === conflict
      && this.state.drafts[conflict.name] === draft
      && this.state.tabs.includes(conflict.name);
    try {
      const data = await this.api.read(path, conflict.name);
      if (!isFresh()) return;
      if (data.content !== draft.content) this.editSequence += 1;
      this.state = {
        ...this.state,
        conflict: null,
        active: conflict.name,
        drafts: { ...this.state.drafts, [conflict.name]: { content: data.content, rev: data.revision, dirty: false } },
      };
      this.publish();
      this.onLog?.(`已从磁盘重新载入 ${conflict.name}（${data.revision}）`);
    } catch (error) {
      if (isFresh()) this.onLog?.(`重新载入失败 ${conflict.name}：${rpcMessage(error)}`, true);
    }
  };

  save = (name: string): Promise<void> => {
    if (this.disposed || isReadOnlyDocument(name)) return Promise.resolve();
    const epoch = this.epoch;
    const path = this.state.path;
    return this.queue.enqueue(name, async () => {
      if (!this.isCurrent(epoch, path) || isReadOnlyDocument(name)) return;
      const draft = this.state.drafts[name];
      if (!draft) return;
      const content = draft.content;
      const revision = draft.rev;
      const saved = await this.api.write(path, name, content, revision);
      if (!this.isCurrent(epoch, path)) return;
      const current = this.state.drafts[name];
      if (!current) return;
      this.state = {
        ...this.state,
        drafts: {
          ...this.state.drafts,
          [name]: mergeSavedDraft(current, { content: saved.content, rev: saved.revision, dirty: false }),
        },
        files: this.state.files.includes(name) ? this.state.files : [...this.state.files, name].sort(),
        conflict: this.state.conflict?.name === name ? null : this.state.conflict,
      };
      this.publish();
      this.onLog?.(`已保存 ${name}（${saved.revision}）`);
    }).catch((error) => {
      if (!this.isCurrent(epoch, path)) return;
      const message = rpcMessage(error);
      if (error instanceof RpcError && error.code === 'CONFLICT') {
        this.state = { ...this.state, conflict: { name, message } };
        this.publish();
      }
      this.onLog?.(`保存失败 ${name}：${message}`, true);
      this.onSaveError?.();
    });
  };

  saveAll = async (): Promise<void> => {
    for (const name of this.state.tabs) {
      if (this.state.drafts[name]?.dirty) await this.save(name);
    }
  };

  dispose = (): void => {
    this.disposed = true;
    this.epoch += 1;
    this.listeners.clear();
    this.queue.clear();
  };

  private isCurrent(epoch: number, path: string): boolean {
    return !this.disposed && this.epoch === epoch && this.state.path === path;
  }

  private publish(): void {
    for (const listener of this.listeners) listener();
  }
}

function sameList(left: string[], right: string[]): boolean {
  return left.length === right.length && left.every((item, index) => item === right[index]);
}

export function useTextDocuments(options: TextDocumentsOptions): TextDocumentsState & Pick<TextDocuments,
  'open' | 'activate' | 'patch' | 'create' | 'close' | 'save' | 'saveAll' | 'dismissConflict' | 'reloadConflict' | 'getSnapshot' | 'getEditSequence'> {
  const documents = useMemo(() => new TextDocuments(options), [options.path]);
  useEffect(() => () => documents.dispose(), [documents]);
  useEffect(() => {
    documents.replaceProject(options.path, options.files, options.directories);
  }, [documents, options.directories, options.files, options.path]);
  const state = useSyncExternalStore(documents.subscribe, documents.getSnapshot, documents.getSnapshot);
  return {
    ...state,
    getSnapshot: documents.getSnapshot,
    getEditSequence: documents.getEditSequence,
    open: documents.open,
    activate: documents.activate,
    patch: documents.patch,
    create: documents.create,
    close: documents.close,
    save: documents.save,
    saveAll: documents.saveAll,
    dismissConflict: documents.dismissConflict,
    reloadConflict: documents.reloadConflict,
  };
}
