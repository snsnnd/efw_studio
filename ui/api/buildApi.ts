import { call, onEvent, type RpcError } from '../rpc';
import type { ArtifactRef, BuildDoctor } from '../types';
import type { RpcCall } from './fileApi';

export interface BuildStarted { session: string }
export type BuildEvent = {
  event: string;
  artifacts?: ArtifactRef[];
  audit?: Record<string, unknown>;
  release_eligible?: boolean;
  [key: string]: unknown;
};
export type BuildEventUnsubscribe = () => void;
export type BuildEventSource = (
  listener: (event: BuildEvent) => void,
  onError?: (error: RpcError) => void,
) => BuildEventUnsubscribe;

export interface BuildApi {
  doctor(path: string): Promise<BuildDoctor>;
  run(path: string): Promise<BuildStarted>;
  onEvent(listener: (event: BuildEvent) => void): BuildEventUnsubscribe;
}

export function createBuildApi(request: RpcCall = call, events: BuildEventSource = onEvent): BuildApi {
  return {
    doctor: (path) => request<BuildDoctor>('build.doctor', { path }),
    run: (path) => request<BuildStarted>('build.run', { path }),
    onEvent: (listener) => events(listener),
  };
}
