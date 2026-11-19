import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { MenuBar, type MenuDef } from '../components/MenuBar';
import { MigrationPanel } from '../components/MigrationPanel';
import { QuickOpen } from '../components/QuickOpen';
import { SearchView } from '../components/SearchView';
import { SourceEditor } from '../components/SourceEditor';
import { V2PlanPanel } from '../components/V2PlanPanel';
import {
  ChevronDownIcon, ChevronRightIcon, CloseIcon, DiagramIcon, DebugRunIcon, ErrorIcon, ExtensionsIcon,
  FilesIcon, FolderIcon, GearIcon, NewFileIcon, RefreshIcon, SearchIcon, SourceControlIcon, WarningIcon,
  fileGlyph,
} from '../components/icons';
import { mergeSavedDraft } from '../drafts';
import { getActiveEditor } from '../editorBus';
import { languageFor } from '../monaco';
import { call, onEvent, RpcError } from '../rpc';
import { useStore } from '../store';
import type { BlueprintLayout, BuildDiagnostic, BuildDoctor, Diagnostic, FileData, Opened, V2Diagnostic } from '../types';

interface Draft { content: string; rev: string; dirty: boolean }
interface OutLine { at: number; text: string; error?: boolean }
interface TreeNode { name: string; path: string; kind: 'dir' | 'file'; children?: TreeNode[] }

const NEW_FILE_RE = /^(src|board)\/[a-zA-Z0-9_/-]+\.(c|h)$/;
const DEFAULT_NEW: Record<string, string> = { '.c': '#include "app.h"\n', '.h': '' };

/** 文件列表 → 文件树：目录在前、字母序。 */
function buildTree(files: string[], directories: string[] = []): TreeNode[] {
  const root: TreeNode[] = [];
  const dirs = new Map<string, TreeNode>();
  const ensureDir = (path: string): TreeNode => {
    const found = dirs.get(path);
    if (found) return found;
    const parts = path.split('/');
    const node: TreeNode = { name: parts[parts.length - 1], path, kind: 'dir', children: [] };
    dirs.set(path, node);
    const parent = parts.slice(0, -1).join('/');
    (parent ? ensureDir(parent).children! : root).push(node);
    return node;
  };
  for (const directory of directories) ensureDir(directory);
  for (const f of files) {
    const parts = f.split('/');
    if (parts.length === 1) root.push({ name: parts[0], path: f, kind: 'file' });
    else ensureDir(parts.slice(0, -1).join('/')).children!.push({ name: parts[parts.length - 1], path: f, kind: 'file' });
  }
  const sort = (nodes: TreeNode[]) => {
    nodes.sort((a, b) => (a.kind === b.kind ? a.name.localeCompare(b.name) : a.kind === 'dir' ? -1 : 1));
    for (const n of nodes) if (n.kind === 'dir') sort(n.children!);
  };
  sort(root);
  return root;
}

/** v2 诊断 → 编辑器问题面板/Monaco 共用形状。 */
function toEditorDiagnostic(item: V2Diagnostic): Diagnostic {
  const at = item.file
    ? `${item.file}${item.line ? `:${item.line}` : ''}`
    : (item.json_pointer ?? item.node_id ?? item.code);
  return {
    level: item.level,
    at,
    message: item.message,
    hint: item.hint,
    file: item.file || undefined,
    line: item.line ?? undefined,
  };
}

/** 构建诊断 → 问题面板/Monaco 共用形状。 */
function sameProjectPath(left: unknown, right: string): boolean {
  if (typeof left !== 'string') return false;
  return left.replace(/\\/g, '/').replace(/\/+$/, '') === right.replace(/\\/g, '/').replace(/\/+$/, '');
}

function buildToEditorDiagnostic(item: BuildDiagnostic): Diagnostic {
  const level = item.severity === 'warning' ? 'warn' : item.severity === 'info' ? 'info' : 'error';
  const at = item.file ? `${item.file}${item.line ? `:${item.line}` : ''}` : (item.code ?? item.source);
  return {
    level,
    at,
    message: item.message,
    hint: item.raw,
    file: item.file || undefined,
    line: item.line ?? undefined,
  };
}


export default function Editor({ project }: { project: Opened }) {
  const { closeProject, reload } = useStore();
  const modelVersion = project.model_version ?? (project.model as { version?: number }).version;
  const v2Mode = project.mode ? project.mode === 'v2' : modelVersion === 2;
  const [v2Model, setV2Model] = useState<Record<string, unknown>>(project.model);
  const [v2Layout, setV2Layout] = useState<BlueprintLayout>(project.layout ?? { version: 1, nodes: {}, views: {} });
  const [v2Revisions, setV2Revisions] = useState({ model: project.revision, layout: project.layout_revision ?? '' });
  const [tabs, setTabs] = useState<string[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [files, setFiles] = useState<string[]>(project.files);
  const [directories, setDirectories] = useState<string[]>(project.directories);
  const [generated, setGenerated] = useState<string[]>(project.generated);
  const [panel, setPanel] = useState<'problems' | 'output' | null>(null);
  const [output, setOutput] = useState<OutLine[]>([]);
  const [newName, setNewName] = useState('');
  const [newing, setNewing] = useState(false);
  const [dirsOpen, setDirsOpen] = useState<Record<string, boolean>>({});
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sideView, setSideView] = useState<'explorer' | 'search'>('explorer');
  const [gearOpen, setGearOpen] = useState(false);
  const [quick, setQuick] = useState<'files' | 'goto' | null>(null);
  const [view, setView] = useState<'blueprint' | 'migration' | 'editor'>(v2Mode ? 'blueprint' : 'migration');
  const showBlueprint = view === 'blueprint';
  const showMigration = view === 'migration';
  const [functionCards, setFunctionCards] = useState(project.functions);
  const [v2Diagnostics, setV2Diagnostics] = useState<Diagnostic[]>([]);
  const [buildDiagnostics, setBuildDiagnostics] = useState<Diagnostic[]>([]);
  const [checkToken, setCheckToken] = useState(0);
  const sideRef = useRef<HTMLElement | null>(null);
  const gearRef = useRef<HTMLSpanElement | null>(null);
  const [cursor, setCursor] = useState({ line: 1, col: 1 });
  const [jump, setJump] = useState<{ file: string; line: number; col?: number; token: number } | null>(null);
  const newInputRef = useRef<HTMLInputElement | null>(null);
  const draftsRef = useRef(drafts);
  const filesRef = useRef(files);
  const tabsRef = useRef(tabs);
  const saveQueuesRef = useRef(new Map<string, Promise<void>>());
  const buildSessionRef = useRef<string | null>(null);
  draftsRef.current = drafts;
  filesRef.current = files;
  tabsRef.current = tabs;
  const jumpTokenRef = useRef(0);
  const problemIdxRef = useRef(0);
  const problems = useMemo(() => [...v2Diagnostics, ...buildDiagnostics], [v2Diagnostics, buildDiagnostics]);
  const projectModeRef = useRef({ path: project.path, v2: v2Mode });
  const emitDiagnostics = useCallback((items: V2Diagnostic[]) => {
    setV2Diagnostics(items.map(toEditorDiagnostic));
  }, []);
  useEffect(() => {
    const previous = projectModeRef.current;
    const switched = previous.path !== project.path || previous.v2 !== v2Mode;
    projectModeRef.current = { path: project.path, v2: v2Mode };
    if (switched) {
      setView(v2Mode ? 'blueprint' : 'migration');
      setV2Diagnostics([]);
      setBuildDiagnostics([]);
    }
    setV2Model(project.model);
    setV2Layout(project.layout ?? { version: 1, nodes: {}, views: {} });
    setV2Revisions({ model: project.revision, layout: project.layout_revision ?? '' });
  }, [project, v2Mode]);

  const log = useCallback((text: string, error = false) => {
    setOutput((lines) => [...lines, { at: Date.now(), text, error }].slice(-200));
  }, []);

  useEffect(() => {
    setFiles(project.files);
    setDirectories(project.directories);
    setGenerated(project.generated);
    setFunctionCards(project.functions);
  }, [project]);
  useEffect(() => { if (newing) newInputRef.current?.focus(); }, [newing]);

  // v1 只展示迁移面板；v2 诊断由蓝图页的 blueprint.check 提供。
  useEffect(() => {
    if (project.index && !project.index.fresh) {
      log(`源码索引构建中：${project.index.pending.length} 个文件待解析。`);
    }
  }, [project, log]);

  const patchDraft = useCallback((name: string, patch: Partial<Draft>) => {
    setDrafts((all) => ({ ...all, [name]: { ...all[name], ...patch } }));
  }, []);

  const openFile = useCallback(async (name: string): Promise<boolean> => {
    setView('editor');
    if (tabsRef.current.includes(name)) { setActive(name); setCursor({ line: 1, col: 1 }); return true; }
    try {
      const data = await call<FileData>('file.read', { path: project.path, name });
      setDrafts((all) => ({ ...all, [name]: { content: data.content, rev: data.revision, dirty: false } }));
      // 两次快速点击可能都在 await 前通过检查；追加时再去重。
      setTabs((all) => (all.includes(name) ? all : [...all, name]));
      setActive(name);
      setCursor({ line: 1, col: 1 });
      return true;
    } catch (e) {
      log(`打开失败 ${name}：${(e as Error).message}`, true);
      return false;
    }
  }, [project.path, log]);

  /** 打开（或激活）文件并跳到指定行列——问题面板与搜索结果共用这一个入口。 */
  const revealInFile = useCallback(async (file: string, line: number, col?: number) => {
    if (!tabsRef.current.includes(file) && !(await openFile(file))) return;
    setActive(file);
    setJump({ file, line, col, token: ++jumpTokenRef.current });
    setCursor({ line, col: col ?? 1 });
  }, [openFile]);

  const jumpTo = useCallback(async (d: Diagnostic) => {
    if (!d.file) return;
    await revealInFile(d.file, d.line ?? 1);
  }, [revealInFile]);

  const saveFile = useCallback((name: string): Promise<void> => {
    if (name.startsWith('generated/')) return Promise.resolve(); // generated/ 归工具，只读
    const previous = saveQueuesRef.current.get(name) ?? Promise.resolve();
    const run = previous.catch(() => undefined).then(async () => {
      const draft = draftsRef.current[name];
      if (!draft) return;
      const saved = await call<FileData>('file.write', {
        path: project.path, name, content: draft.content, rev: draft.rev,
      });
      // 服务端 revision 向前推进，但请求期间用户新输入的内容不能被响应覆盖。
      setDrafts((all) => {
        const current = all[name];
        if (!current) return all;
        return { ...all, [name]: mergeSavedDraft(current, { content: saved.content, rev: saved.revision, dirty: false }) };
      });
      log(`已保存 ${name}（${saved.revision}）`);
      if (!filesRef.current.includes(name)) setFiles((all) => [...all, name].sort());
      const latest = draftsRef.current[name];
      if (name === 'efw.json' && latest?.content === saved.content) {
        // 文本编辑模型后交给 v2 检查与画布重新载入；仍有新输入时等下一次保存。
        void reload().then(() => setCheckToken((value) => value + 1));
      }
    }).catch((e: unknown) => {
      const err = e as RpcError;
      log(`保存失败 ${name}：${err.message ?? (e as Error).message}`, true);
      setPanel('output');
    });
    saveQueuesRef.current.set(name, run);
    void run.finally(() => {
      if (saveQueuesRef.current.get(name) === run) saveQueuesRef.current.delete(name);
    });
    return run;
  }, [project.path, log, reload]);

  const saveActive = useCallback(async () => {
    if (active) await saveFile(active);
  }, [active, saveFile]);

  const saveAll = useCallback(async () => {
    for (const t of tabs) {
      if (drafts[t]?.dirty) await saveFile(t);
    }
  }, [tabs, drafts, saveFile]);

  const closeTab = useCallback((name: string) => {
    const draft = drafts[name];
    if (draft?.dirty && !window.confirm(`${name} 有未保存的修改，确定关闭吗？`)) return;
    const idx = tabs.indexOf(name);
    const next = tabs.filter((n) => n !== name);
    setTabs(next);
    if (active === name) {
      setActive(next[Math.min(idx, next.length - 1)] ?? null);
      setCursor({ line: 1, col: 1 });
    }
    setDrafts((all) => {
      if (!(name in all)) return all;
      const rest = { ...all };
      delete rest[name];
      return rest;
    });
  }, [drafts, tabs, active]);

  const createFile = useCallback(() => {
    const name = newName.trim();
    if (!NEW_FILE_RE.test(name)) {
      log(`新建文件失败：${name || '（空）'}。格式应为 src/ 或 board/ 下的 .c/.h，例如 src/app.c`, true);
      return;
    }
    if (tabs.includes(name)) { setActive(name); setNewName(''); setNewing(false); return; }
    setDrafts((all) => ({ ...all, [name]: { content: DEFAULT_NEW[name.endsWith('.c') ? '.c' : '.h'], rev: '', dirty: true } }));
    setTabs((all) => [...all, name]);
    setActive(name);
    setCursor({ line: 1, col: 1 });
    setNewName('');
    setNewing(false);
  }, [newName, tabs, log]);

  /** v2 生成走蓝图页的“预览 → 显式提交”；v1 只能先迁移。 */
  const generateNow = useCallback(() => {
    setView(v2Mode ? 'blueprint' : 'migration');
    setPanel(null);
    log(v2Mode ? '请在“蓝图 v2”中先预览，再显式提交生成。' : '请先迁移到 v2，再生成。');
  }, [log, v2Mode]);

  /** 构建：cmake 子进程，日志经事件流实时进输出面板。 */
  const runBuild = useCallback(async () => {
    setPanel((cur) => cur ?? 'output');
    try {
      const report = await call<BuildDoctor>('build.doctor', { path: project.path });
      const interesting = report.checks.filter((item) => item.status === 'error' || item.status === 'warning');
      log(`构建体检：${report.platform.kind}/${report.platform.backend} · ${report.ok ? '无阻塞' : '存在阻塞'}`);
      for (const item of interesting.slice(0, 12)) {
        log(`${item.id}：${item.message}${item.hint ? `（${item.hint}）` : ''}`, item.status === 'error');
      }
      if (!report.ok) return;
      if (report.platform.backend !== 'host_cmake') {
        log(`该工程由 ${report.platform.backend === 'keil' ? 'Keil' : '外部工具链'} 构建；Studio 只做只读预检。`, true);
        return;
      }
      const started = await call<{ session: string }>('build.run', { path: project.path });
      // build.start 通常先到；若事件尚未到达，用响应里的 session 作为后续过滤依据。
      if (!buildSessionRef.current) buildSessionRef.current = started.session;
    } catch (e) {
      log(`构建启动失败：${(e as Error).message}`, true);
      setPanel('output');
    }
  }, [project.path, log]);

  // 构建事件流 → 输出面板（开发桥 SSE 与 Electron IPC 都会转发到这里）
  useEffect(() => onEvent((ev) => {
    if (ev.event === 'build.start') {
      if (!sameProjectPath(ev.path, project.path)) return;
      buildSessionRef.current = typeof ev.session === 'string' ? ev.session : null;
      setBuildDiagnostics([]);
      log('构建开始…');
      return;
    }
    if (ev.event === 'build.log' || ev.event === 'build.stage' || ev.event === 'build.diagnostics' || ev.event === 'build.done') {
      if (!buildSessionRef.current || ev.session !== buildSessionRef.current) return;
    }
    if (ev.event === 'build.log') {
      setOutput((lines) => [...lines, { at: Date.now(), text: String(ev.text ?? '') }].slice(-200));
    } else if (ev.event === 'build.stage') {
      if (ev.stage) log(`构建阶段：${String(ev.stage)}`);
    } else if (ev.event === 'build.diagnostics') {
      const items = Array.isArray(ev.diagnostics) ? (ev.diagnostics as BuildDiagnostic[]) : [];
      setBuildDiagnostics(items.map(buildToEditorDiagnostic));
      const summary = (ev.summary ?? {}) as { errors?: number; warnings?: number };
      if (items.length) log(`构建诊断：${summary.errors ?? 0} error / ${summary.warnings ?? 0} warning`, (summary.errors ?? 0) > 0);
    } else if (ev.event === 'build.done') {
      const items = Array.isArray(ev.diagnostics) ? (ev.diagnostics as BuildDiagnostic[]) : [];
      if (items.length) setBuildDiagnostics(items.map(buildToEditorDiagnostic));
      const duration = typeof ev.duration_ms === 'number' ? `（${ev.duration_ms} ms）` : '';
      log(String(ev.code) === '0' || ev.ok ? `构建成功${duration}。` : `构建失败（exit ${ev.code}）${duration}。`, !ev.ok);
      buildSessionRef.current = null;
    } else if (ev.event === 'index.start' && sameProjectPath(ev.path, project.path)) log('源码索引更新中…');
    else if (ev.event === 'index.updated' && sameProjectPath(ev.path, project.path)) {
      log(`源码索引已更新：${String(ev.files ?? 0)} 个文件。`);
      void reload().then(() => setCheckToken((value) => value + 1));
    } else if (ev.event === 'index.error' && sameProjectPath(ev.path, project.path)) {
      log(`源码索引失败：${String(ev.message ?? '未知错误')}`, true);
    }
  }), [log, project.path, reload]);

  const stepProblem = useCallback((dir: 1 | -1) => {
    const list = problems.filter((d) => d.file);
    if (!list.length) return;
    problemIdxRef.current = (problemIdxRef.current + dir + list.length) % list.length;
    void jumpTo(list[problemIdxRef.current]);
  }, [problems, jumpTo]);

  const gotoLine = useCallback((line: number) => {
    if (!active) return;
    setJump({ file: active, line, token: ++jumpTokenRef.current });
    setCursor({ line, col: 1 });
  }, [active]);

  const hasProblems = problems.some((d) => d.file);

  /** 活动栏行为照 VS Code：点非活动图标切换视图，点活动图标收起/展开侧栏。 */
  const toggleSide = useCallback((view: 'explorer' | 'search') => {
    if (sideView === view && sidebarOpen) setSidebarOpen(false);
    else { setSideView(view); setSidebarOpen(true); }
  }, [sideView, sidebarOpen]);

  const openCanvas = useCallback(() => {
    setView(v2Mode ? 'blueprint' : 'migration');
    setPanel(null);
  }, [v2Mode]);

  const openSearch = useCallback(() => {
    setSideView('search');
    setSidebarOpen(true);
  }, []);

  useEffect(() => {
    if (!gearOpen) return;
    const onDown = (e: MouseEvent) => {
      if (!gearRef.current?.contains(e.target as Node)) setGearOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [gearOpen]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.shiftKey && !e.altKey) {
        const k = e.key.toLowerCase();
        if (k === 'm') { e.preventDefault(); setPanel('problems'); return; }
        if (k === 'u') { e.preventDefault(); setPanel('output'); return; }
        if (k === 'f') { e.preventDefault(); openSearch(); return; }
        if (k === 'e') { e.preventDefault(); setSideView('explorer'); setSidebarOpen(true); requestAnimationFrame(() => sideRef.current?.focus()); return; }
        return;
      }
      if (mod && !e.shiftKey && !e.altKey) {
        const k = e.key.toLowerCase();
        if (k === 's') { e.preventDefault(); if (!showBlueprint) void saveActive(); return; }
        if (k === 'w') { e.preventDefault(); if (view !== 'editor') setView('editor'); else if (active) closeTab(active); return; }
        if (k === 'b') { e.preventDefault(); setSidebarOpen((v) => !v); return; }
        if (k === 'p') { e.preventDefault(); setQuick('files'); return; }
        // Ctrl+G 在编辑器内聚焦时交给 Monaco 自带的转到行
        if (k === 'g') {
          if (document.activeElement?.closest?.('.monaco-editor')) return;
          e.preventDefault();
          setQuick('goto');
          return;
        }
        if (k === 'n') { e.preventDefault(); setNewing(true); return; }
        return;
      }
      if (e.key === 'F8') { e.preventDefault(); stepProblem(e.shiftKey ? -1 : 1); }
      else if (e.key === 'F7') { e.preventDefault(); void runBuild(); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [saveActive, closeTab, active, stepProblem, openSearch, runBuild, view]);

  const tree = useMemo(() => buildTree(['efw.json', ...files], directories), [files, directories]);
  const counts = useMemo(() => ({
    errors: problems.filter((d) => d.level === 'error').length,
    warns: problems.filter((d) => d.level === 'warn').length,
  }), [problems]);
  // 活动文件的诊断 → Monaco 标记（错误/警告波浪线）
  const activeMarkers = useMemo(() => (
    active
      ? problems
        .filter((d) => d.file === active && d.line)
        .map((d) => ({ line: d.line as number, level: d.level, message: d.message }))
      : []
  ), [problems, active]);
  const crumbs = useMemo(() => {
    if (showMigration) return [project.name, '迁移到 v2'];
    if (showBlueprint) return [project.name, '蓝图 v2'];
    return active ? [project.name, ...active.split('/')] : [];
  }, [active, project.name, showBlueprint, showMigration]);
  const langLabel = showMigration || showBlueprint ? null : !active ? null : active.endsWith('.json') ? 'JSON' : 'C';

  // 编辑类命令经 editorBus 下发给活动编辑器；没有打开文件时置灰
  const edRun = (id: string) => () => getActiveEditor()?.trigger('efw-menu', id, null);
  const hasDirty = tabs.some((t) => drafts[t]?.dirty);
  const menus: MenuDef[] = [
    { label: '文件', items: [
      { label: '新建文件...', kb: 'Ctrl+N', run: () => setNewing(true) },
      { sep: true },
      { label: '打开项目…', run: () => closeProject() },
      { sep: true },
      { label: '保存', kb: 'Ctrl+S', run: () => void saveActive(), disabled: !active },
      { label: '全部保存', run: () => void saveAll(), disabled: !hasDirty },
      { sep: true },
      { label: '关闭编辑器', kb: 'Ctrl+W', run: () => { if (active) closeTab(active); }, disabled: !active },
    ] },
    { label: '编辑', items: [
      { label: '撤销', kb: 'Ctrl+Z', run: edRun('undo'), disabled: !active },
      { label: '重做', kb: 'Ctrl+Y', run: edRun('redo'), disabled: !active },
      { sep: true },
      { label: '剪切', kb: 'Ctrl+X', run: edRun('editor.action.clipboardCutAction'), disabled: !active },
      { label: '复制', kb: 'Ctrl+C', run: edRun('editor.action.clipboardCopyAction'), disabled: !active },
      { label: '粘贴', kb: 'Ctrl+V', run: edRun('editor.action.clipboardPasteAction'), disabled: !active },
      { sep: true },
      { label: '查找', kb: 'Ctrl+F', run: edRun('actions.find'), disabled: !active },
      { label: '替换', kb: 'Ctrl+H', run: edRun('editor.action.startFindReplaceAction'), disabled: !active },
      { sep: true },
      { label: '切换行注释', kb: 'Ctrl+;', run: edRun('editor.action.commentLine'), disabled: !active },
    ] },
    { label: '选择', items: [
      { label: '全选', kb: 'Ctrl+A', run: edRun('editor.action.selectAll'), disabled: !active },
      { sep: true },
      { label: '复制行向下', kb: 'Shift+Alt+↓', run: edRun('editor.action.copyLinesDownAction'), disabled: !active },
      { label: '复制行向上', kb: 'Shift+Alt+↑', run: edRun('editor.action.copyLinesUpAction'), disabled: !active },
      { label: '移动行向下', kb: 'Alt+↓', run: edRun('editor.action.moveLinesDownAction'), disabled: !active },
      { label: '移动行向上', kb: 'Alt+↑', run: edRun('editor.action.moveLinesUpAction'), disabled: !active },
    ] },
    { label: '查看', items: [
      { label: v2Mode ? '蓝图 v2' : '迁移到 v2', run: () => openCanvas() },
      { label: '问题', kb: 'Ctrl+Shift+M', run: () => setPanel('problems') },
      { label: '输出', kb: 'Ctrl+Shift+U', run: () => setPanel('output') },
      { label: '搜索', kb: 'Ctrl+Shift+F', run: openSearch },
      { sep: true },
      { label: '切换侧边栏', kb: 'Ctrl+B', run: () => setSidebarOpen((v) => !v) },
      { label: '资源管理器', kb: 'Ctrl+Shift+E', run: () => {
        setSideView('explorer');
        setSidebarOpen(true);
        requestAnimationFrame(() => sideRef.current?.focus());
      } },
    ] },
    { label: '转到', items: [
      { label: '转到文件...', kb: 'Ctrl+P', run: () => setQuick('files') },
      { label: '转到行/列...', kb: 'Ctrl+G', run: () => setQuick('goto'), disabled: !active },
      { sep: true },
      { label: '下一个问题', kb: 'F8', run: () => stepProblem(1), disabled: !hasProblems },
      { label: '上一个问题', kb: 'Shift+F8', run: () => stepProblem(-1), disabled: !hasProblems },
    ] },
    { label: '运行', items: [
      { label: '生成 generated/', run: () => void generateNow() },
      { label: '配置并构建（CMake）', kb: 'F7', run: () => void runBuild(), disabled: project.platform?.kind === 'stm32' },
      { sep: true },
      { label: '启动调试', kb: 'F5', disabled: true },
      { label: '无调试运行', kb: 'Ctrl+F5', disabled: true },
      { label: '停止调试', kb: 'Shift+F5', disabled: true },
    ] },
    { label: '终端', items: [
      { label: '新建终端', kb: 'Ctrl+`', disabled: true },
    ] },
    { label: '帮助', items: [
      { label: '欢迎页', run: () => closeProject() },
      { sep: true },
      { label: '关于', run: () => window.alert('EFW Studio 0.1.0\n本地优先的嵌入式 C 最小编辑器\nReact + Monaco + Python 服务（stdio JSON Lines）') },
    ] },
  ];

  const renderTree = (nodes: TreeNode[], depth: number) => nodes.map((n) => {
    if (n.kind === 'dir') {
      return (
        <div key={n.path}>
          <div className="tree-row" data-id={`dir-${n.path}`} style={{ paddingLeft: depth * 8 + 4 }} onClick={() => setDirsOpen((o) => ({ ...o, [n.path]: o[n.path] === false ? true : false }))}>
            <span className="twisty">{dirsOpen[n.path] === false ? <ChevronRightIcon size={14} /> : <ChevronDownIcon size={14} />}</span>
            <span className="glyph"><FolderIcon size={16} /></span>
            <span className="name">{n.name}</span>
          </div>
          {dirsOpen[n.path] !== false && renderTree(n.children!, depth + 1)}
        </div>
      );
    }
    return (
      <div key={n.path} className={`tree-row ${active === n.path ? 'selected' : ''}`} style={{ paddingLeft: depth * 8 + 4 }}
        data-id={`file-${n.path}`} onClick={() => void openFile(n.path)}>
        <span className="twisty empty" />
        <span className="glyph file">{fileGlyph(n.name)}</span>
        <span className="name">{n.name}</span>
      </div>
    );
  });

  return (
    <div className="shell" data-id="editor">
      <header className="titlebar">
        <MenuBar menus={menus} />
        <div className="command-center" title={project.path}>
          <SearchIcon size={12} />
          <span className="cc-name">{project.name}</span>
        </div>
        <div className="titlebar-right">
          {!v2Mode && (
            <button className="btn" data-id="migrate-open"
              onClick={() => { setView('migration'); setPanel(null); }}>
              迁移到 v2
            </button>
          )}
          <button className="btn" data-id="switch-project" onClick={() => closeProject()}>切换项目</button>
        </div>
      </header>

      <div className={`body ${sidebarOpen ? '' : 'no-side'}`}>
        <nav className="activitybar" aria-label="活动栏">
          <button className={`act ${sideView === 'explorer' ? 'active' : ''}`} title="资源管理器"
            aria-label="资源管理器" data-id="act-explorer" onClick={() => toggleSide('explorer')}><FilesIcon size={24} /></button>
          <button className={`act ${sideView === 'search' ? 'active' : ''}`} title="搜索"
            aria-label="搜索" data-id="act-search" onClick={() => toggleSide('search')}><SearchIcon size={24} /></button>
          <button className="act" title="源代码管理（尚未实现）"><SourceControlIcon size={24} /></button>
          <button className="act" title="运行和调试（尚未实现）"><DebugRunIcon size={24} /></button>
          <button className="act" title="扩展（尚未实现）"><ExtensionsIcon size={24} /></button>
          <span className="spacer" />
          <span className="gear-wrap" ref={gearRef}>
            <button className={`act ${gearOpen ? 'active' : ''}`} title="管理" aria-label="管理"
              data-id="act-gear" onClick={() => setGearOpen((v) => !v)}><GearIcon size={22} /></button>
            {gearOpen && (
              <div className="menu-dropdown up gear-menu" role="menu">
                <button className="menu-item-row" role="menuitem" onClick={() => { setGearOpen(false); closeProject(); }}>
                  <span>欢迎页</span>
                </button>
                <div className="menu-sep" />
                <button className="menu-item-row" role="menuitem" onClick={() => {
                  setGearOpen(false);
                  window.alert('EFW Studio 0.1.0\n本地优先的嵌入式 C 最小编辑器\nReact + Monaco + Python 服务（stdio JSON Lines）');
                }}>
                  <span>关于</span>
                </button>
              </div>
            )}
          </span>
        </nav>

        <aside ref={sideRef} tabIndex={-1} className="sidebar" aria-label="侧边栏" hidden={!sidebarOpen}>
          {sideView === 'search' ? (
            <SearchView projectPath={project.path} autoFocus onJump={(f, l, c) => void revealInFile(f, l, c)} />
          ) : (
            <>
          <div className="section-header">
            <span className="chev"><ChevronDownIcon size={14} /></span>
            <span className="proj-name" title={project.path}>{project.name}</span>
            <span className="actions">
              <button title="新建文件" aria-label="新建文件" onClick={() => setNewing((v) => !v)}><NewFileIcon size={15} /></button>
              <button title="从磁盘重新载入项目" aria-label="重新载入" data-id="reload" onClick={() => void reload()}><RefreshIcon size={15} /></button>
            </span>
          </div>

          {newing && (
            <form className="newfile-row" onSubmit={(e) => { e.preventDefault(); createFile(); }}>
              <input ref={newInputRef} data-id="new-file" value={newName} onChange={(e) => setNewName(e.target.value)}
                placeholder="src/new.c · board/gpio.h" aria-label="新建文件"
                onKeyDown={(e) => { if (e.key === 'Escape') setNewing(false); }} />
              <button className="btn" type="submit" data-id="new-file-btn">新建</button>
            </form>
          )}

          <div className="tree">
            {renderTree(tree, 0)}
            {generated.length > 0 && (
              <>
                <div className="tree-row tree-group" style={{ paddingLeft: 4 }}>
                  <span className="twisty empty" />
                  <span className="glyph"><FolderIcon size={16} /></span>
                  <span className="name">generated/</span>
                  <span className="note">工具生成</span>
                </div>
                {generated.map((f) => (
                  <div key={f} className={`tree-row ${active === f ? 'selected' : ''}`} data-id={`file-${f}`}
                    style={{ paddingLeft: 12 }} onClick={() => void openFile(f)}>
                    <span className="twisty empty" />
                    <span className="glyph file">{fileGlyph(f)}</span>
                    <span className="name">{f.slice('generated/'.length)}</span>
                  </div>
                ))}
              </>
            )}
          </div>
            </>
          )}
        </aside>

        <section className="editor-area">
          <div className="tabsbar">
            <div className="tabs" role="tablist">
              <div role="tab" aria-selected={view !== 'editor'}
                className={`tab pinned ${view !== 'editor' ? 'active' : ''}`}
                data-id="tab-blueprint" title={v2Mode ? '蓝图 v2（resolved 端口 + layout 坐标）' : '迁移到 v2（legacy 模型不再编辑）'}
                 onClick={openCanvas}>
                <span className="glyph"><DiagramIcon size={14} /></span>
                <span className="tname">{v2Mode ? '蓝图 v2' : '迁移到 v2'}</span>
              </div>
              {tabs.map((t) => (
                <div key={t} role="tab" aria-selected={view === 'editor' && t === active}
                  className={`tab ${view === 'editor' && t === active ? 'active' : ''} ${drafts[t]?.dirty ? 'dirty' : ''}`}
                  onClick={() => { setActive(t); setView('editor'); setCursor({ line: 1, col: 1 }); }}>
                  <span className="glyph">{fileGlyph(t, 14)}</span>
                  <span className="tname">{t.split('/').pop()}</span>
                  {drafts[t]?.dirty && <span className="dirty-dot" aria-label="未保存" />}
                  <button className="close" aria-label={`关闭 ${t}`} onClick={(e) => { e.stopPropagation(); closeTab(t); }}><CloseIcon size={13} /></button>
                </div>
              ))}
            </div>
          </div>

          <div className="breadcrumbs">
            {crumbs.map((c, i) => (
              <span key={i} className="crumb">
                {i > 0 && <span className="sep"><ChevronRightIcon size={11} /></span>}
                {i === crumbs.length - 1 && <span className="glyph">{fileGlyph(c, 13)}</span>}
                {c}
              </span>
            ))}
          </div>

          <div className="monaco-wrap">
            {showMigration ? (
              <MigrationPanel path={project.path} onMigrated={() => void reload()} />
            ) : showBlueprint ? (
              <V2PlanPanel
                path={project.path}
                model={v2Model}
                layout={v2Layout}
                modelRevision={v2Revisions.model}
                layoutRevision={v2Revisions.layout}
                functions={functionCards}
                layoutError={project.layout_error}
                layoutWarnings={project.layout_warnings}
                refreshToken={checkToken}
                onDiagnostics={emitDiagnostics}
                onSaved={(next) => {
                  setV2Model(next.model);
                  setV2Layout(next.layout);
                  setV2Revisions({ model: next.modelRevision, layout: next.layoutRevision });
                }}
                onGenerated={(list) => { setGenerated(list); setFiles((all) => all); }}
              />
            ) : active && drafts[active] ? (
              <SourceEditor
                key={active}
                path={active}
                language={languageFor(active)}
                value={drafts[active].content}
                readOnly={active.startsWith('generated/')}
                onCursor={setCursor}
                markers={activeMarkers}
                jump={jump && jump.file === active ? { line: jump.line, col: jump.col, token: jump.token } : null}
                onChange={(v) => patchDraft(active, { content: v, dirty: true })}
                onRejected={() => log('模板结构只读：只能修改 EFW USER BEGIN/END 之间的用户逻辑。')}
              />
            ) : (
              <div className="empty">在资源管理器中打开一个文件，或点上方 <NewFileIcon size={13} /> 新建 .c / .h 文件。</div>
            )}
          </div>

          <div className="panel">
            <div className="panel-head">
              <button className={`panel-tab ${panel === 'problems' ? 'active' : ''}`} data-id="tab-problems"
                onClick={() => setPanel(panel === 'problems' ? null : 'problems')}>
                问题{problems.length ? <span data-id="problems-count">{problems.length}</span> : null}
              </button>
              <button className={`panel-tab ${panel === 'output' ? 'active' : ''}`} data-id="tab-output"
                onClick={() => setPanel(panel === 'output' ? null : 'output')}>输出</button>
              <span className="right">
                <button title="收起面板" aria-label="收起面板" data-id="panel-close" onClick={() => setPanel(null)}><ChevronDownIcon size={15} /></button>
              </span>
            </div>
            {panel === 'problems' && (
              <div className="panel-body" data-id="problems-body">
                {problems.length === 0
                  ? <p className="empty-hint">没有问题。蓝图检查通过。</p>
                  : problems.map((d, i) => (
                      <div key={i} className={`diag-row ${d.level} ${d.file ? 'clickable' : ''}`} title={d.hint}
                        data-id={d.file ? `problem-${i}` : undefined}
                        onClick={() => void jumpTo(d)}>
                        <span className="lvl">{d.level === 'error' ? <ErrorIcon size={14} /> : d.level === 'warn' ? <WarningIcon size={14} /> : 'ℹ'}</span>
                        <span className="msg">{d.message}</span>
                        <span className="at">{d.at}</span>
                      </div>
                    ))}
              </div>
            )}
            {panel === 'output' && (
              <div className="panel-body" data-id="output-body">
                {output.length === 0
                  ? <p className="empty-hint">暂无输出。</p>
                  : output.map((l, i) => (
                    <div key={i} className={`out-line ${l.error ? 'error' : ''}`}>
                      <span className="ts">{new Date(l.at).toLocaleTimeString('zh-CN', { hour12: false })}</span>{l.text}
                    </div>
                  ))}
              </div>
            )}
          </div>
        </section>
      </div>

      <footer className="statusbar">
        <span className="sb-item" data-id="status-problems">
          <ErrorIcon size={13} /> {counts.errors}
          <WarningIcon size={13} /> {counts.warns}
        </span>
        <span className="right">
          {view !== 'editor' && <span className="sb-item id" data-id="status-file">{showMigration ? '迁移到 v2' : '蓝图 v2'}</span>}
          {view === 'editor' && active && <span className="sb-item id" data-id="status-file">{drafts[active]?.dirty ? `${active} ●` : active}</span>}
          {view === 'editor' && active && <span className="sb-item">行 {cursor.line}，列 {cursor.col}</span>}
          <span className="sb-item">空格: 4</span>
          <span className="sb-item">UTF-8</span>
          <span className="sb-item">LF</span>
          {langLabel && <span className="sb-item" data-id="status-lang">{langLabel}</span>}
        </span>
      </footer>

      {quick && (
        <QuickOpen mode={quick} files={[...files, ...generated]} projectName={project.name}
          onOpenFile={(f) => void openFile(f)} onGotoLine={gotoLine} onClose={() => setQuick(null)} />
      )}
    </div>
  );
}
