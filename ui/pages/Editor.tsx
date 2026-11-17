import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Blueprint, serializeBlueprint } from '../components/Blueprint';
import { BlueprintTree } from '../components/BlueprintTree';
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
import { getActiveEditor } from '../editorBus';
import { languageFor } from '../monaco';
import { call, onEvent, RpcError } from '../rpc';
import { useStore } from '../store';
import type { Analysis, Diagnostic, EfwModel, FileData, Opened } from '../types';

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

export default function Editor({ project }: { project: Opened }) {
  const { closeProject, reload } = useStore();
  const modelVersion = project.model_version ?? (project.model as { version?: number }).version;
  const v2Mode = project.mode ? project.mode === 'v2' : modelVersion === 2;
  const [tabs, setTabs] = useState<string[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [files, setFiles] = useState<string[]>(project.files);
  const [directories, setDirectories] = useState<string[]>(project.directories);
  const [generated, setGenerated] = useState<string[]>(project.generated);
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [panel, setPanel] = useState<'problems' | 'output' | null>(null);
  const [output, setOutput] = useState<OutLine[]>([]);
  const [newName, setNewName] = useState('');
  const [newing, setNewing] = useState(false);
  const [dirsOpen, setDirsOpen] = useState<Record<string, boolean>>({});
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sideView, setSideView] = useState<'explorer' | 'search' | 'blueprint'>('explorer');
  const [blueprintDraft, setBlueprintDraft] = useState<EfwModel>(project.model as unknown as EfwModel);
  const [blueprintFocus, setBlueprintFocus] = useState<{ graphId?: string; nodeId?: string; token: number } | null>(null);
  const [gearOpen, setGearOpen] = useState(false);
  const [quick, setQuick] = useState<'files' | 'goto' | null>(null);
  const [showBlueprint, setShowBlueprint] = useState(v2Mode);
  const [showMigration, setShowMigration] = useState(false);
  const [blueprintDirty, setBlueprintDirty] = useState(false);
  const [functionCards, setFunctionCards] = useState(project.functions);
  const blueprintSaveRef = useRef<() => Promise<void>>(() => Promise.resolve());
  const sideRef = useRef<HTMLElement | null>(null);
  const gearRef = useRef<HTMLSpanElement | null>(null);
  const [cursor, setCursor] = useState({ line: 1, col: 1 });
  const [jump, setJump] = useState<{ file: string; line: number; col?: number; token: number } | null>(null);
  const savingRef = useRef(false);
  const newInputRef = useRef<HTMLInputElement | null>(null);
  const jumpTokenRef = useRef(0);
  const problemIdxRef = useRef(0);
  // efw.json 保存后模型会变，分析始终用这份最新模型；重新载入/换项目时以磁盘为准
  const modelRef = useRef<EfwModel>(project.model as unknown as EfwModel);
  useEffect(() => {
    modelRef.current = project.model as unknown as EfwModel;
    setBlueprintDraft(project.model as unknown as EfwModel);
    setShowBlueprint(v2Mode);
    setShowMigration(false);
    setBlueprintDirty(false);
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

  const runAnalyze = useCallback(async (): Promise<Analysis | null> => {
    if (v2Mode) return null;
    const info = await call<Analysis>('project.analyze', { path: project.path, model: modelRef.current as unknown as Record<string, unknown> });
    setAnalysis(info);
    if (info.functions) setFunctionCards(info.functions);
    if (info.diagnostics.some((d) => d.level === 'error')) setPanel((cur) => cur ?? 'problems');
    return info;
  }, [project.path, v2Mode]);

  const ensureModuleDirectory = useCallback(async (moduleId: string, sourceDir: string) => {
    try {
      const result = await call<{ name: string; directories: string[] }>('project.ensure_dir', {
        path: project.path, name: sourceDir,
      });
      setDirectories(result.directories);
      log(`已创建模块源码目录 ${result.name}`);
    } catch (e) {
      log(`创建模块源码目录失败：${(e as Error).message}`, true);
    }
  }, [project.path, log]);

  /** 蓝图保存：序列化后的 efw.json 内容走同一条 revision 链。 */
  const blueprintSave = useCallback(async (content: string) => {
    const rev = drafts['efw.json']?.rev ?? project.revision;
    const saved = await call<FileData>('file.write', { path: project.path, name: 'efw.json', content, rev });
    setDrafts((all) => ({ ...all, 'efw.json': { content: saved.content, rev: saved.revision, dirty: false } }));
    const savedModel = JSON.parse(content) as EfwModel;
    modelRef.current = savedModel;
    setBlueprintDraft(savedModel);
    setBlueprintDirty(false);
    await runAnalyze();
    setPanel('output');
    log(`已保存 efw.json（蓝图）（${saved.revision}）`);
  }, [drafts, project.path, project.revision, runAnalyze, log]);

  const saveBlueprintDraft = useCallback(async () => {
    if (!blueprintDirty) return;
    await blueprintSave(serializeBlueprint(blueprintDraft));
  }, [blueprintDirty, blueprintDraft, blueprintSave]);

  // 打开项目即分析一次；之后每次保存也会重跑（C 签名诊断要跟着源码刷新）
  useEffect(() => {
    if (project.index && !project.index.fresh) {
      log(`源码索引构建中：${project.index.pending.length} 个文件待解析。`);
      return;
    }
    void runAnalyze().catch((e) => log(`分析失败：${(e as Error).message}`, true));
  }, [project, runAnalyze, log]);

  const patchDraft = useCallback((name: string, patch: Partial<Draft>) => {
    setDrafts((all) => ({ ...all, [name]: { ...all[name], ...patch } }));
  }, []);

  const openFile = useCallback(async (name: string) => {
    setShowBlueprint(false);
    if (tabs.includes(name)) { setActive(name); setCursor({ line: 1, col: 1 }); return; }
    try {
      const data = await call<FileData>('file.read', { path: project.path, name });
      setDrafts((all) => ({ ...all, [name]: { content: data.content, rev: data.revision, dirty: false } }));
      setTabs((all) => [...all, name]);
      setActive(name);
      setCursor({ line: 1, col: 1 });
    } catch (e) {
      log(`打开失败 ${name}：${(e as Error).message}`, true);
    }
  }, [tabs, project.path, log]);

  /** 打开（或激活）文件并跳到指定行列——问题面板与搜索结果共用这一个入口。 */
  const revealInFile = useCallback(async (file: string, line: number, col?: number) => {
    if (!tabs.includes(file)) await openFile(file);
    else setActive(file);
    setJump({ file, line, col, token: ++jumpTokenRef.current });
    setCursor({ line, col: col ?? 1 });
  }, [tabs, openFile]);

  const jumpTo = useCallback(async (d: Diagnostic) => {
    if (!d.file) return;
    await revealInFile(d.file, d.line ?? 1);
  }, [revealInFile]);

  const saveFile = useCallback(async (name: string, propagate = false) => {
    if (savingRef.current) return;
    if (name.startsWith('generated/')) return; // generated/ 归工具，只读
    const draft = drafts[name];
    if (!draft) return;
    savingRef.current = true;
    try {
      const saved = await call<FileData>('file.write', {
        path: project.path, name, content: draft.content, rev: draft.rev,
      });
      setDrafts((all) => ({ ...all, [name]: { content: saved.content, rev: saved.revision, dirty: false } }));
      log(`已保存 ${name}（${saved.revision}）`);
      if (!files.includes(name)) setFiles((all) => [...all, name].sort());
       if (name === 'efw.json') {
         const savedModel = JSON.parse(draft.content) as EfwModel;
         modelRef.current = savedModel;
         setBlueprintDraft(savedModel);
         setBlueprintDirty(false);
       }
       await runAnalyze();
    } catch (e) {
      const err = e as RpcError;
      log(`保存失败 ${name}：${err.message ?? (e as Error).message}`, true);
      setPanel('output');
      if (propagate) throw e;
    } finally {
      savingRef.current = false;
    }
  }, [drafts, files, project.path, log, runAnalyze]);

  const saveActive = useCallback(async () => {
    if (active) await saveFile(active);
  }, [active, saveFile]);

  const saveAll = useCallback(async () => {
    for (const t of tabs) {
      if (drafts[t]?.dirty) await saveFile(t);
    }
  }, [tabs, drafts, saveFile]);

  const changeSourceProperty = useCallback(async (functionName: string, property: string, value: number | boolean) => {
    const sourceFunction = functionCards.find((item) => item.name === functionName);
    if (!sourceFunction) throw new Error(`未找到函数 ${functionName}`);
    const draft = drafts[sourceFunction.file];
    if (draft?.dirty) throw new Error(`请先保存 ${sourceFunction.file}，再修改源码属性`);
    const file = draft ?? await call<FileData>('file.read', { path: project.path, name: sourceFunction.file });
    const result = await call<{ file: FileData; functions: typeof functionCards }>('source.property.set', {
      path: project.path,
      function: functionName,
      property,
      value,
      rev: file.rev,
    });
    if (draft) setDrafts((all) => ({ ...all, [sourceFunction.file]: { content: result.file.content, rev: result.file.revision, dirty: false } }));
    setFunctionCards(result.functions);
    await runAnalyze();
    log(`已修改源码属性 ${functionName}.${property}`);
  }, [drafts, functionCards, log, project.path, runAnalyze]);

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

  /** 生成：预览 → 提交（generated/ 归工具，一键完成，两阶段协议保证不写旧预览）。 */
  const generateNow = useCallback(async () => {
    if (v2Mode) {
      setShowMigration(false);
      setShowBlueprint(true);
      log('v2 工程请在“执行计划”中先预览，再显式提交生成。');
      return;
    }
    try {
      const textDraftDirty = !!drafts['efw.json']?.dirty;
      if (textDraftDirty && blueprintDirty) {
        throw new Error('efw.json 同时存在文本和蓝图未保存修改，请只保留一种编辑方式后再生成。');
      }
      for (const tab of tabs) {
        if (tab !== 'efw.json' && drafts[tab]?.dirty) await saveFile(tab, true);
      }
      if (textDraftDirty) await saveFile('efw.json', true);
      else if (blueprintDirty) await saveBlueprintDraft();
      const preview = await call<{ token: string; files: { name: string; content: string }[] }>('generate.preview', { path: project.path });
      const result = await call<{ files: string[]; generated: string[] }>('generate.commit', { path: project.path, token: preview.token });
      setGenerated(result.generated);
      log(`已生成：${result.files.join('、')}`);
      setFiles((all) => all); // generated/ 组单独展示，files 不变
    } catch (e) {
      log(`生成失败：${(e as Error).message}`, true);
      setPanel('output');
    }
  }, [blueprintDirty, drafts, project.path, saveBlueprintDraft, saveFile, tabs, log, v2Mode]);

  /** 构建：cmake 子进程，日志经事件流实时进输出面板。 */
  const runBuild = useCallback(async () => {
    if (project.platform?.kind === 'stm32') {
      log('STM32 工程保持由 Keil MDK 构建；EFW 只生成 generated/efw_runtime.c/.h。', true);
      setPanel((cur) => cur ?? 'output');
      return;
    }
    try {
      setPanel((cur) => cur ?? 'output');
      await call<{ session: string }>('build.run', { path: project.path });
    } catch (e) {
      log(`构建启动失败：${(e as Error).message}`, true);
      setPanel('output');
    }
  }, [project.path, log]);

  // 构建事件流 → 输出面板（开发桥 SSE 与 Electron IPC 都会转发到这里）
  useEffect(() => onEvent((ev) => {
    if (ev.event === 'build.start') log('构建开始…');
    else if (ev.event === 'build.log') setOutput((lines) => [...lines, { at: Date.now(), text: String(ev.text ?? '') }].slice(-200));
    else if (ev.event === 'build.done') log(String(ev.code) === '0' || ev.ok ? '构建成功。' : `构建失败（exit ${ev.code}）。`, !ev.ok);
    else if (ev.event === 'index.start' && ev.path === project.path) log('源码索引更新中…');
    else if (ev.event === 'index.updated' && ev.path === project.path) {
      log(`源码索引已更新：${String(ev.files ?? 0)} 个文件。`);
      void runAnalyze().catch((e) => log(`重新载入索引失败：${(e as Error).message}`, true));
    } else if (ev.event === 'index.error' && ev.path === project.path) {
      log(`源码索引失败：${String(ev.message ?? '未知错误')}`, true);
    }
  }), [log, project.path, runAnalyze]);

  const stepProblem = useCallback((dir: 1 | -1) => {
    const list = analysis?.diagnostics.filter((d) => d.file) ?? [];
    if (!list.length) return;
    problemIdxRef.current = (problemIdxRef.current + dir + list.length) % list.length;
    void jumpTo(list[problemIdxRef.current]);
  }, [analysis, jumpTo]);

  const gotoLine = useCallback((line: number) => {
    if (!active) return;
    setJump({ file: active, line, token: ++jumpTokenRef.current });
    setCursor({ line, col: 1 });
  }, [active]);

  const hasProblems = !!analysis?.diagnostics.some((d) => d.file);

  /** 活动栏行为照 VS Code：点非活动图标切换视图，点活动图标收起/展开侧栏。 */
  const toggleSide = useCallback((view: 'explorer' | 'search' | 'blueprint') => {
    if (sideView === view && sidebarOpen) setSidebarOpen(false);
    else { setSideView(view); setSidebarOpen(true); }
  }, [sideView, sidebarOpen]);

  /** 蓝图树导航：打开对应层级并选中目标。 */
  const openBlueprint = useCallback((target?: { graphId?: string; nodeId?: string }) => {
    setShowBlueprint(true);
    setSidebarOpen(true);
    setSideView('blueprint');
    setBlueprintFocus({ graphId: target?.graphId, nodeId: target?.nodeId, token: Date.now() });
  }, []);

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
        if (k === 's') { e.preventDefault(); if (showBlueprint) void blueprintSaveRef.current(); else void saveActive(); return; }
        if (k === 'w') { e.preventDefault(); if (showBlueprint) setShowBlueprint(false); else if (active) closeTab(active); return; }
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
  }, [saveActive, closeTab, active, stepProblem, openSearch, runBuild, showBlueprint]);

  const tree = useMemo(() => buildTree(['efw.json', ...files], directories), [files, directories]);
  const counts = useMemo(() => ({
    errors: analysis?.diagnostics.filter((d) => d.level === 'error').length ?? 0,
    warns: analysis?.diagnostics.filter((d) => d.level === 'warn').length ?? 0,
  }), [analysis]);
  // 活动文件的诊断 → Monaco 标记（错误/警告波浪线）
  const activeMarkers = useMemo(() => (
    analysis && active
      ? analysis.diagnostics
        .filter((d) => d.file === active && d.line)
        .map((d) => ({ line: d.line as number, level: d.level, message: d.message }))
      : []
  ), [analysis, active]);
  const crumbs = useMemo(() => {
    if (showMigration) return [project.name, '迁移到 v2'];
    if (showBlueprint) return v2Mode ? [project.name, '执行计划'] : [project.name, 'efw.json', '蓝图'];
    return active ? [project.name, ...active.split('/')] : [];
  }, [active, project.name, showBlueprint, showMigration, v2Mode]);
  const langLabel = showMigration ? null : showBlueprint ? (v2Mode ? null : 'JSON') : !active ? null : active.endsWith('.json') ? 'JSON' : 'C';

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
      { label: '蓝图', run: () => openBlueprint() },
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
              onClick={() => { setShowMigration(true); setShowBlueprint(false); setPanel(null); }}>
              迁移到 v2
            </button>
          )}
          <button className="btn" data-id="switch-project" onClick={() => closeProject()}>切换项目</button>
        </div>
      </header>

      <div className={`body ${sidebarOpen ? '' : 'no-side'}`}>
        <nav className="activitybar" aria-label="活动栏">
          <button className={`act ${sideView === 'blueprint' ? 'active' : ''}`} title={v2Mode ? '执行计划' : '蓝图'}
            aria-label={v2Mode ? '执行计划' : '蓝图'} data-id="act-blueprint" hidden={v2Mode}
            onClick={() => toggleSide('blueprint')}><DiagramIcon size={24} /></button>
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
          ) : sideView === 'blueprint' ? (
              <BlueprintTree model={blueprintDraft} currentGraphId={blueprintFocus?.graphId} onOpen={openBlueprint} />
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
              <div role="tab" aria-selected={showBlueprint}
                className={`tab pinned ${showBlueprint ? 'active' : ''} ${blueprintDirty ? 'dirty' : ''}`}
                data-id="tab-blueprint" title={v2Mode ? '蓝图 v2 执行计划（只读）' : 'efw.json 蓝图（信号 / 数据流 / 状态机）'}
                 onClick={() => { setShowBlueprint(true); setShowMigration(false); setPanel(null); }}>
                <span className="glyph"><DiagramIcon size={14} /></span>
                <span className="tname">{v2Mode ? '执行计划' : '蓝图'}</span>
              </div>
              {tabs.map((t) => (
                <div key={t} role="tab" aria-selected={!showBlueprint && t === active}
                  className={`tab ${t === active ? 'active' : ''} ${drafts[t]?.dirty ? 'dirty' : ''}`}
                  onClick={() => { setActive(t); setShowBlueprint(false); setCursor({ line: 1, col: 1 }); }}>
                  <span className="glyph">{fileGlyph(t, 14)}</span>
                  <span className="tname">{t.split('/').pop()}</span>
                  {drafts[t]?.dirty
                    ? <span className="dirty-dot" aria-label="未保存" />
                    : <button className="close" aria-label={`关闭 ${t}`} onClick={(e) => { e.stopPropagation(); closeTab(t); }}><CloseIcon size={13} /></button>}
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
              <MigrationPanel path={project.path} onMigrated={() => reload()} />
            ) : showBlueprint ? (
              v2Mode ? (
                <V2PlanPanel
                  path={project.path}
                  layout={project.layout}
                  layoutError={project.layout_error}
                  layoutWarnings={project.layout_warnings}
                  onGenerated={(list) => { setGenerated(list); setFiles((all) => all); }}
                />
              ) : (
                <Blueprint
                  model={modelRef.current as unknown as EfwModel}
                  draft={blueprintDraft}
                  functions={functionCards}
                  locked={!!drafts['efw.json']?.dirty}
                  registerSave={(fn) => { blueprintSaveRef.current = fn; }}
                  onDirtyChange={setBlueprintDirty}
                  onSave={(content) => blueprintSave(content)}
                   onDraftChange={setBlueprintDraft}
                   focus={blueprintFocus}
                   onCreateModule={ensureModuleDirectory}
                   onSourcePropertyChange={changeSourceProperty}
                 />
              )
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
                问题{analysis && analysis.diagnostics.length ? <span data-id="problems-count">{analysis.diagnostics.length}</span> : null}
              </button>
              <button className={`panel-tab ${panel === 'output' ? 'active' : ''}`} data-id="tab-output"
                onClick={() => setPanel(panel === 'output' ? null : 'output')}>输出</button>
              <span className="right">
                <button title="收起面板" aria-label="收起面板" data-id="panel-close" onClick={() => setPanel(null)}><ChevronDownIcon size={15} /></button>
              </span>
            </div>
            {panel === 'problems' && (
              <div className="panel-body" data-id="problems-body">
                {analysis === null
                  ? <p className="empty-hint">正在分析…</p>
                  : analysis.diagnostics.length === 0
                    ? <p className="empty-hint">没有问题。模型分析通过。</p>
                    : analysis.diagnostics.map((d, i) => (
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
          {showBlueprint && <span className="sb-item id" data-id="status-file">蓝图 · efw.json{blueprintDirty ? ' ●' : ''}</span>}
          {!showBlueprint && active && <span className="sb-item id" data-id="status-file">{drafts[active]?.dirty ? `${active} ●` : active}</span>}
          {!showBlueprint && active && <span className="sb-item">行 {cursor.line}，列 {cursor.col}</span>}
          <span className="sb-item">空格: 4</span>
          <span className="sb-item">UTF-8</span>
          <span className="sb-item">LF</span>
          {langLabel && <span className="sb-item" data-id="status-lang">{langLabel}</span>}
          {analysis && <span className="sb-item id" title="模型 hash">{analysis.hash}</span>}
        </span>
      </footer>

      {quick && (
        <QuickOpen mode={quick} files={[...files, ...generated]} projectName={project.name}
          onOpenFile={(f) => void openFile(f)} onGotoLine={gotoLine} onClose={() => setQuick(null)} />
      )}
    </div>
  );
}
