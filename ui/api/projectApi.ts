import { call } from '../rpc';
import type { Opened } from '../types';
import type { RpcCall } from './fileApi';

export interface ProjectApi {
  open(path: string): Promise<Opened>;
  create(path: string, name?: string): Promise<Opened>;
  importProject(path: string): Promise<Opened>;
  reload(path: string): Promise<Opened>;
}

export function createProjectApi(request: RpcCall = call): ProjectApi {
  return {
    open: (path) => request<Opened>('project.open', { path }),
    create: (path, name) => request<Opened>('project.create', { path, ...(name ? { name } : {}) }),
    importProject: (path) => request<Opened>('project.import', { path }),
    reload: (path) => request<Opened>('project.open', { path }),
  };
}
