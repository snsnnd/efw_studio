import { call, onEvent, type RpcError } from '../rpc';
import { createBlueprintApi, type BlueprintApi } from './blueprintApi';
import { createBuildApi, type BuildApi } from './buildApi';
import { createComponentApi, type ComponentApi } from './componentApi';
import { createFileApi, type FileApi, type RpcCall } from './fileApi';
import { createProjectApi, type ProjectApi } from './projectApi';
import { createTargetApi, type TargetApi } from './targetApi';
import type { SearchResult } from '../types';

export type StudioEvent = { event: string; [key: string]: unknown };
export type StudioEventListener = (event: StudioEvent) => void;
export type StudioEventSource = (listener: StudioEventListener, onError?: (error: RpcError) => void) => () => void;

export interface StudioTransport {
  call: RpcCall;
  onEvent: StudioEventSource;
}

export interface SearchApi {
  search(path: string, query: string, regex: boolean, caseSensitive: boolean): Promise<SearchResult>;
}

export interface StudioApi {
  transport: StudioTransport;
  project: ProjectApi;
  file: FileApi;
  component: ComponentApi;
  blueprint: BlueprintApi;
  build: BuildApi;
  target: TargetApi;
  search: SearchApi;
}

export function createStudioApi(transport: StudioTransport = { call, onEvent }): StudioApi {
  const request = transport.call;
  return {
    transport,
    project: createProjectApi(request),
    file: createFileApi(request),
    component: createComponentApi(request),
    blueprint: createBlueprintApi(request),
    build: createBuildApi(request, transport.onEvent),
    target: createTargetApi(request),
    search: {
      search: (path, query, regex, caseSensitive) => request<SearchResult>('project.search', {
        path, query, regex, case_sensitive: caseSensitive,
      }),
    },
  };
}

/** Stable default for current React entry points; tests should inject a fake transport. */
export const studioApi = createStudioApi();
