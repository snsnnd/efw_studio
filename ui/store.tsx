import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { createLatestRequestGate } from './requestGate';
import { studioApi } from './api/studioApi';
import type { Opened } from './types';
import type { V2BlueprintSaved } from './sessions/BlueprintSession';

// 只管项目生命周期（open/create/close/reload/recent）。
// 草稿、Tab、面板、诊断都是 Editor 的局部状态；React 不读磁盘、不推导业务语义，一切经 call()。

export interface RecentProject { path: string; name: string }

interface Store {
  project: Opened | null;
  busy: boolean;
  error: string | null;
  open: (path: string) => Promise<void>;
  importProject: (path: string) => Promise<void>;
  create: (path: string, name: string) => Promise<void>;
  reload: () => Promise<void>;
  closeProject: () => Promise<void>;
  acceptBlueprintSave: (path: string, saved: V2BlueprintSaved) => void;
  registerLeaveGuard: (guard: () => Promise<boolean>) => () => void;
  recent: () => RecentProject[];
}

const Ctx = createContext<Store | null>(null);
const LAST = 'efw.lastProject';
const RECENT = 'efw.recentProjects';

/** 最近打开的项目：欢迎页一键回到手头的工程。 */
function readRecent(): RecentProject[] {
  try {
    const raw = localStorage.getItem(RECENT);
    const list = raw ? JSON.parse(raw) : [];
    return Array.isArray(list) ? list.filter((x) => x && typeof x.path === 'string') : [];
  } catch { return []; }
}

export function forgetRecent(path: string) {
  try { localStorage.setItem(RECENT, JSON.stringify(readRecent().filter((x) => x.path !== path))); } catch { /* 忽略 */ }
}

function pushRecent(entry: RecentProject) {
  try {
    localStorage.setItem(RECENT, JSON.stringify([entry, ...readRecent().filter((x) => x.path !== entry.path)].slice(0, 6)));
  } catch { /* 隐私模式下写不进去，忽略 */ }
}

export function StoreProvider({ children }: { children: ReactNode }) {
  const [project, setProject] = useState<Opened | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const projectRef = useRef<Opened | null>(null);
  const gateRef = useRef(createLatestRequestGate());
  const leaveGuardRef = useRef<(() => Promise<boolean>) | null>(null);
  const saveEpochRef = useRef(0);
  projectRef.current = project;

  const registerLeaveGuard = useCallback((guard: () => Promise<boolean>) => {
    leaveGuardRef.current = guard;
    return () => { if (leaveGuardRef.current === guard) leaveGuardRef.current = null; };
  }, []);

  const guard = useCallback(async (work: (token: number) => Promise<void>) => {
    const token = gateRef.current.begin();
    setBusy(true);
    setError(null);
    try { await work(token); }
    catch (e) {
      if (gateRef.current.isCurrent(token)) setError((e as Error).message);
    } finally {
      if (gateRef.current.isCurrent(token)) setBusy(false);
    }
  }, []);

  const remember = useCallback((p: Opened) => {
    projectRef.current = p;
    setProject(p);
    try {
      localStorage.setItem(LAST, p.path);
      pushRecent({ path: p.path, name: p.name });
    } catch { /* 忽略 */ }
  }, []);

  const open = useCallback(
    (path: string) => guard(async (token) => {
      if (leaveGuardRef.current && !(await leaveGuardRef.current())) return;
      const loaded = await studioApi.project.open(path);
      if (gateRef.current.isCurrent(token)) remember(loaded);
    }),
    [guard, remember],
  );

  const importProject = useCallback(
    (path: string) => guard(async (token) => {
      if (leaveGuardRef.current && !(await leaveGuardRef.current())) return;
      const loaded = await studioApi.project.importProject(path);
      if (gateRef.current.isCurrent(token)) remember(loaded);
    }),
    [guard, remember],
  );

  const create = useCallback(
    (path: string, name: string) => guard(async (token) => {
      if (leaveGuardRef.current && !(await leaveGuardRef.current())) return;
      const loaded = await studioApi.project.create(path, name);
      if (gateRef.current.isCurrent(token)) remember(loaded);
    }),
    [guard, remember],
  );

  const acceptBlueprintSave = useCallback((path: string, saved: V2BlueprintSaved) => {
    const current = projectRef.current;
    if (!current || current.path !== path) return;
    saveEpochRef.current += 1;
    const next = { ...current, model: saved.model, layout: saved.layout, revision: saved.modelRevision,
      layout_revision: saved.layoutRevision, layout_error: null, layout_warnings: [] };
    projectRef.current = next;
    setProject(next);
  }, []);

  const reload = useCallback(() => guard(async (token) => {
    const current = projectRef.current;
    if (!current) return;
    const saveEpoch = saveEpochRef.current;
    const loaded = await studioApi.project.reload(current.path);
    // 关闭/切换项目期间返回的旧 reload 不允许把旧工程复活。
    if (gateRef.current.isCurrent(token) && projectRef.current?.path === current.path && saveEpochRef.current === saveEpoch) {
      remember(loaded);
    }
  }), [guard, remember]);

  /** 回到欢迎页：清 lastProject，并让所有在途请求失效。 */
  const closeProject = useCallback(async () => {
    const token = gateRef.current.begin();
    if (leaveGuardRef.current && !(await leaveGuardRef.current())) return;
    if (!gateRef.current.isCurrent(token)) return;
    gateRef.current.invalidate();
    projectRef.current = null;
    setProject(null);
    setBusy(false);
    setError(null);
    try { localStorage.removeItem(LAST); } catch { /* 忽略 */ }
  }, []);

  const recent = useCallback(() => readRecent(), []);

  useEffect(() => {
    let last: string | null = null;
    try { last = localStorage.getItem(LAST); } catch { /* 忽略 */ }
    if (last) void open(last);
  }, [open]);

  return <Ctx.Provider value={{ project, busy, error, open, importProject, create, reload, closeProject, acceptBlueprintSave, registerLeaveGuard, recent }}>{children}</Ctx.Provider>;
}

export function useStore(): Store {
  const s = useContext(Ctx);
  if (!s) throw new Error('StoreProvider missing');
  return s;
}
