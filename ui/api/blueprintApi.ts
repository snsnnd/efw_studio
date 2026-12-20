import { call } from '../rpc';
import type {
  BlueprintResolveResult, BlueprintSaveResult, V2Check, V2Commit, V2LinkCheck, V2Preview,
} from '../types';
import type { BlueprintLayout } from '../types';
import type { RpcCall } from './fileApi';

export interface BlueprintSaveRequest {
  path: string;
  operation_id: string;
  model: Record<string, unknown>;
  layout?: BlueprintLayout;
  revisions: { model: string; layout?: string };
}

export type BlueprintOperation =
  | {
      op: 'insert_component';
      id: string;
      type: string;
      parent?: string;
      component?: Record<string, unknown>;
      props?: Record<string, unknown>;
      bindings?: Record<string, unknown>;
      label?: string;
    }
  | { op: 'remove_component'; id?: string; ids?: string[] }
  | {
      op: 'insert_link';
      link?: unknown;
      id?: string;
      kind?: string;
      channel?: 'event' | 'data';
      from_node?: string;
      from_port?: string;
      to_node?: string;
      to_port?: string;
    }
  | { op: 'remove_link'; id: string }
  | { op: 'set_property'; id: string; key: string; value?: unknown; delete?: boolean }
  | { op: 'set_label'; id: string; label: string | null }
  | { op: 'set_binding'; id: string; name: string; binding?: unknown; clear?: boolean; function?: string; args?: unknown[]; returns?: unknown; context?: unknown }
  | { op: 'move_node'; id: string; node?: string; x: number; y: number };

export interface BlueprintApplyRequest {
  path: string;
  operation_id: string;
  operations: BlueprintOperation[];
  revisions: { model: string; layout?: string };
}

export interface BlueprintApplyResult {
  saved: boolean;
  operation_id: string;
  revisions: Record<string, string>;
  replayed: boolean;
  changed: boolean;
  applied: Record<string, unknown>[];
  removed: string[];
  model: Record<string, unknown>;
  layout: BlueprintLayout;
}

export interface BlueprintApi {
  resolve(path: string, model: Record<string, unknown>): Promise<BlueprintResolveResult>;
  check(path: string): Promise<V2Check>;
  save(request: BlueprintSaveRequest): Promise<BlueprintSaveResult>;
  apply(request: BlueprintApplyRequest): Promise<BlueprintApplyResult>;
  connectionCheck(request: Record<string, unknown>): Promise<V2LinkCheck>;
  preview(path: string, token?: string): Promise<V2Preview>;
  commit(path: string, token: string, operationId?: string): Promise<V2Commit>;
}

export function newOperationId(prefix = 'operation'): string {
  const crypto = globalThis.crypto as Crypto | undefined;
  if (crypto?.randomUUID) return crypto.randomUUID();
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export function createBlueprintApi(request: RpcCall = call): BlueprintApi {
  return {
    resolve: (path, model) => request<BlueprintResolveResult>('blueprint.resolve', { path, model }),
    check: (path) => request<V2Check>('blueprint.check', { path }),
    save: (params) => request<BlueprintSaveResult>('blueprint.save', { ...params }),
    apply: (params) => request<BlueprintApplyResult>('blueprint.apply', { ...params }),
    connectionCheck: (params) => request<V2LinkCheck>('blueprint.connection.check', params),
    preview: (path, token) => request<V2Preview>('generate.v2.preview', { path, ...(token ? { token } : {}) }),
    commit: (path, token, operationId = newOperationId('generate')) => request<V2Commit>('generate.v2.commit', {
      path, token, operation_id: operationId,
    }),
  };
}
