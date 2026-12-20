import { call } from '../rpc';
import type { FileData } from '../types';

export type RpcCall = <T>(method: string, params?: Record<string, unknown>) => Promise<T>;

export interface FileApi {
  read(path: string, name: string): Promise<FileData>;
  write(path: string, name: string, content: string, revision: string): Promise<FileData>;
}

export function createFileApi(request: RpcCall = call): FileApi {
  return {
    read: (path, name) => request<FileData>('file.read', { path, name }),
    write: (path, name, content, revision) => request<FileData>('file.write', {
      path, name, content, rev: revision,
    }),
  };
}
