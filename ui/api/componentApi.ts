import type { ComponentCatalog, ComponentDescriptor, V2Diagnostic } from '../types';
import type { RpcCall } from './fileApi';
import { call } from '../rpc';

export interface ComponentCheckResult {
  ok: boolean;
  status: 'contract-invalid' | 'contract-only' | 'implementation-invalid' | 'implementation-ready';
  diagnostics: V2Diagnostic[];
}

export interface ComponentApi {
  list(path: string): Promise<ComponentCatalog>;
  check(path: string, descriptor: ComponentDescriptor): Promise<ComponentCheckResult>;
  save(path: string, descriptor: ComponentDescriptor, revision?: string): Promise<ComponentCatalog>;
  delete(path: string, id: string, revision?: string): Promise<ComponentCatalog>;
}

export function createComponentApi(request: RpcCall = call): ComponentApi {
  return {
    list: (path) => request<ComponentCatalog>('component.list', { path }),
    check: (path, descriptor) => request<ComponentCheckResult>('component.check', { path, descriptor }),
    save: (path, descriptor, revision) => request<ComponentCatalog>('component.save', {
      path, descriptor, ...(revision !== undefined ? { revision } : {}),
    }),
    delete: (path, id, revision) => request<ComponentCatalog>('component.delete', {
      path, id, ...(revision !== undefined ? { revision } : {}),
    }),
  };
}
