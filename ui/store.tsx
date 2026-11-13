import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { call } from './rpc';
import type { Opened } from './types';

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
  closeProject: () => void;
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
  projectRef.current = project;

  const guard = useCallback(async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try { await work(); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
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
    (path: string) => guard(async () => { remember(await call<Opened>('project.open', { path })); }),
    [guard, remember],
  );

  const importProject = useCallback(
    (path: string) => guard(async () => { remember(await call<Opened>('project.import', { path })); }),
    [guard, remember],
  );

  const create = useCallback(
    (path: string, name: string) => guard(async () => { remember(await call<Opened>('project.create', { path, name })); }),
    [guard, remember],
  );

  const reload = useCallback(() => guard(async () => {
    const current = projectRef.current;
    if (!current) return;
    remember(await call<Opened>('project.open', { path: current.path }));
  }), [guard, remember]);

  /** 回到欢迎页：清 lastProject，免得下次进来又打开它。 */
  const closeProject = useCallback(() => {
    projectRef.current = null;
    setProject(null);
    setError(null);
    try { localStorage.removeItem(LAST); } catch { /* 忽略 */ }
  }, []);

  const recent = useCallback(() => readRecent(), []);

  useEffect(() => {
    let last: string | null = null;
    try { last = localStorage.getItem(LAST); } catch { /* 忽略 */ }
    if (last) void open(last);
  }, [open]);

  return <Ctx.Provider value={{ project, busy, error, open, importProject, create, reload, closeProject, recent }}>{children}</Ctx.Provider>;
}

export function useStore(): Store {
  const s = useContext(Ctx);
  if (!s) throw new Error('StoreProvider missing');
  return s;
}
