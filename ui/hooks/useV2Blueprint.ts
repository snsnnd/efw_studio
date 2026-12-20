import { useEffect, useMemo, useRef, useSyncExternalStore } from 'react';
import type { BlueprintLayout, V2Check, V2Commit, V2Preview } from '../types';
import {
  BlueprintSession,
  type BlueprintSnapshot,
  type V2BlueprintSaved,
} from '../sessions/BlueprintSession';

export type { BlueprintSnapshot, V2BlueprintSaved };

export interface BlueprintController {
  model: Record<string, unknown>;
  layout: BlueprintLayout;
  modelRef: { current: Record<string, unknown> };
  layoutRef: { current: BlueprintLayout };
  saving: boolean;
  dirty: boolean;
  saveError: string;
  savingRef: { current: boolean };
  message: string;
  flash: (message: string) => void;
  apply: BlueprintSession['apply'];
  applyOperations: BlueprintSession['applyOperations'];
  setLayoutLive: BlueprintSession['setLayoutLive'];
  commitLayout: BlueprintSession['commitLayout'];
  persist: BlueprintSession['persist'];
  undo: BlueprintSession['undo'];
  redo: BlueprintSession['redo'];
  canUndo: boolean;
  canRedo: boolean;
  checked: V2Check | null;
  checkStale: boolean;
  editorResolved: Record<string, unknown> | null;
  resolving: boolean;
  resolveError: string;
  flushSave: BlueprintSession['flushSave'];
  refreshSources: BlueprintSession['refreshSources'];
  resolveEditor: BlueprintSession['resolveEditor'];
  preview: V2Preview | null;
  commit: V2Commit | null;
  busy: boolean;
  workflowMessage: string;
  runCheck: BlueprintSession['runCheck'];
  runPreview: BlueprintSession['runPreview'];
  runCommit: BlueprintSession['runCommit'];
  checkConnection: BlueprintSession['checkConnection'];
}
interface Options {
  path: string;
  model: Record<string, unknown>;
  layout: BlueprintLayout;
  modelRevision: string;
  layoutRevision: string;
  onSaved: (next: V2BlueprintSaved) => void;
  refreshToken?: number;
}

/** React adapter for the imperative BlueprintSession state owner. */
export function useV2Blueprint({
  path, model, layout, modelRevision, layoutRevision, onSaved, refreshToken = 0,
}: Options) {
  const session = useMemo(() => new BlueprintSession({
    path, model, layout, modelRevision, layoutRevision, onSaved,
  }), [path]);

  useEffect(() => () => session.dispose(), [session]);
  useEffect(() => {
    session.setOnSaved(onSaved);
  }, [onSaved, session]);
  useEffect(() => {
    session.updateExternal({ path, model, layout, modelRevision, layoutRevision });
  }, [layout, layoutRevision, model, modelRevision, path, session]);
  useEffect(() => { void session.resolveEditor(); }, [session]);
  const refreshRef = useRef(refreshToken);
  useEffect(() => {
    if (refreshToken === refreshRef.current) return;
    refreshRef.current = refreshToken;
    session.refreshSources();
  }, [refreshToken, session]);

  const state = useSyncExternalStore(session.subscribe, session.getSnapshot, session.getSnapshot);
  return {
    model: state.model,
    layout: state.layout,
    modelRef: session.modelRef,
    layoutRef: session.layoutRef,
    saving: state.saving,
    dirty: state.dirty,
    saveError: state.saveError,
    savingRef: session.savingRef,
    message: state.message,
    flash: session.flash,
    apply: session.apply,
    applyOperations: session.applyOperations,
    setLayoutLive: session.setLayoutLive,
    commitLayout: session.commitLayout,
    persist: session.persist,
    undo: session.undo,
    redo: session.redo,
    canUndo: state.canUndo,
    canRedo: state.canRedo,
    checked: state.checked,
    checkStale: state.checkStale,
    editorResolved: state.editorResolved,
    resolving: state.resolving,
    resolveError: state.resolveError,
    flushSave: session.flushSave,
    refreshSources: session.refreshSources,
    resolveEditor: session.resolveEditor,
    preview: state.preview,
    commit: state.commit,
    busy: state.busy,
    workflowMessage: state.workflowMessage,
    runCheck: session.runCheck,
    runPreview: session.runPreview,
    runCommit: session.runCommit,
    checkConnection: session.checkConnection,
  } satisfies BlueprintController;
}
