import type { TargetInspect, TargetOperationResult } from '../types';
import type { RpcCall } from './fileApi';
import { call } from '../rpc';

export interface TargetApi {
  inspect(path: string): Promise<TargetInspect>;
  flashPlan(path: string, artifact?: string): Promise<TargetOperationResult>;
  debugPlan(path: string, artifact?: string): Promise<TargetOperationResult>;
  profiles(): Promise<Record<string, unknown>>;
}

export function createTargetApi(request: RpcCall = call): TargetApi {
  return {
    inspect: (path) => request<TargetInspect>('target.inspect', { path }),
    flashPlan: (path, artifact) => request<TargetOperationResult>('target.flash.plan', {
      path,
      ...(artifact ? { artifact } : {}),
    }),
    debugPlan: (path, artifact) => request<TargetOperationResult>('target.debug.plan', {
      path,
      ...(artifact ? { artifact } : {}),
    }),
    profiles: () => request<Record<string, unknown>>('target.profiles', {}),
  };
}
