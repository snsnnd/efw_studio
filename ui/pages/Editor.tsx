import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { MenuBar, type MenuDef } from '../components/MenuBar';
import { QuickOpen } from '../components/QuickOpen';
import { SearchView } from '../components/SearchView';
import { SourceEditor } from '../components/SourceEditor';
import { V2PlanPanel } from '../components/V2PlanPanel';
import { BlueprintSidebar } from '../blueprint/BlueprintSidebar';
import { BlueprintTools } from '../blueprint/BlueprintTools';
import { prepareComponentInsert } from '../components/v2BlueprintController';
import type { V2BlueprintSaved } from '../sessions/BlueprintSession';
import { DocumentTabs, EditorBreadcrumbs } from '../documents/DocumentTabs';
import { BottomPanel } from '../shell/BottomPanel';
import { useElapsed } from '../shell/useElapsed';
import {
  ChevronDownIcon, ChevronRightIcon, DebugRunIcon, DiagramIcon, ErrorIcon, ExtensionsIcon,
  FilesIcon, FolderIcon, GearIcon, NewFileIcon, RefreshIcon, SearchIcon, WarningIcon,
  fileGlyph,
} from '../components/icons';
import { getActiveEditor } from '../editorBus';
import { useTextDocuments, isReadOnlyDocument, type Draft } from '../sessions/TextDocuments';
import { useV2Blueprint } from '../hooks/useV2Blueprint';
import { NODE_TYPES, projectNodeTypes, type NodeTypeSpec } from '../registry/ComponentRegistry';
import { studioApi } from '../api/studioApi';
import { ComponentWorkshop } from '../components/ComponentWorkshop';
import { resolveCanvasTarget, type CanvasFocusTarget } from '../components/v2CanvasModel';
import { useBuildSession } from '../sessions/BuildSession';
import { EditorShell } from '../shell/EditorShell';
import { languageFor } from '../monaco';
import { useStore } from '../store';
import type { BlueprintLayout, Diagnostic, Opened, TargetInspect, V2Diagnostic } from '../types';

interface OutLine { at: number; text: string; error?: boolean }
interface TreeNode { name: string; path: string; kind: 'dir' | 'file'; children?: TreeNode[] }

const NEW_FILE_RE = /^(src|board)\/[a-zA-Z0-9_/-]+\.(c|h)$/;
const DEFAULT_NEW: Record<string, string> = { '.c': '#include "app.h"\n', '.h': '' };
const EMPTY_LAYOUT: BlueprintLayout = { version: 1, nodes: {}, views: {} };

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
    nodeId: item.node_id ?? undefined,
    linkId: item.link_id ?? undefined,
  };
}

/** 构建诊断 → 问题面板/Monaco 共用形状。 */
export default function Editor({ project }: { project: Opened }) {
  const { closeProject, reload, acceptBlueprintSave, registerLeaveGuard } = useStore();
  const [generated, setGenerated] = useState<string[]>(project.generated);
  const [panel, setPanel] = useState<'problems' | 'output' | null>(null);
  const [output, setOutput] = useState<OutLine[]>([]);
  const [newName, setNewName] = useState('');
  const [newing, setNewing] = useState(false);
  const [dirsOpen, setDirsOpen] = useState<Record<string, boolean>>({});
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sideView, setSideView] = useState<'explorer' | 'search' | 'blueprint' | 'tools' | 'components'>('blueprint');
  const [graphId, setGraphId] = useState<string | undefined>(undefined);
  const [projectTypes, setProjectTypes] = useState<NodeTypeSpec[]>([]);
  const componentTypes = useMemo(() => [...NODE_TYPES, ...projectTypes], [projectTypes]);
  const applyCatalog = useCallback((catalog: import('../types').ComponentCatalog) => {
    setProjectTypes(projectNodeTypes(catalog.components));
  }, []);
  const refreshComponents = useCallback(async () => {
    try {
      const catalog = await studioApi.component.list(project.path);
      applyCatalog(catalog);
      return catalog;
    } catch {
      return null;
    }
  }, [applyCatalog, project.path]);
  useEffect(() => { void refreshComponents(); }, [refreshComponents]);
  const [gearOpen, setGearOpen] = useState(false);
  const [quick, setQuick] = useState<'files' | 'goto' | null>(null);
  const quickReturnRef = useRef<HTMLElement | null>(null);
  const openQuick = useCallback((mode: 'files' | 'goto') => {
    quickReturnRef.current = document.activeElement as HTMLElement | null;
    setQuick(mode);
  }, []);
  const closeQuick = useCallback(() => {
    setQuick(null);
    const target = quickReturnRef.current;
    quickReturnRef.current = null;
    requestAnimationFrame(() => target?.focus?.());
  }, []);
  const [view, setView] = useState<'blueprint' | 'editor'>('blueprint');
  const showBlueprint = view === 'blueprint';
  const [functionCards, setFunctionCards] = useState(project.functions);
  const [checkToken, setCheckToken] = useState(0);
  const [canvasFocus, setCanvasFocus] = useState<CanvasFocusTarget | null>(null);
  const onCanvasFocusHandled = useCallback((token: number) => {
    setCanvasFocus((current) => current?.token === token ? null : current);
  }, []);
  const canvasFocusRef = useRef(0);
  const sideRef = useRef<HTMLElement | null>(null);
  const gearRef = useRef<HTMLSpanElement | null>(null);
  const [cursor, setCursor] = useState({ line: 1, col: 1 });
  const [jump, setJump] = useState<{ file: string; line: number; col?: number; token: number } | null>(null);
  const newInputRef = useRef<HTMLInputElement | null>(null);
  const jumpTokenRef = useRef(0);
  const problemIdxRef = useRef(-1);
  const onBlueprintSaved = useCallback((saved: V2BlueprintSaved) => {
    acceptBlueprintSave(project.path, saved);
  }, [acceptBlueprintSave, project.path]);
  const blueprint = useV2Blueprint({
    path: project.path,
    model: project.model,
    layout: project.layout ?? EMPTY_LAYOUT,
    modelRevision: project.revision,
    layoutRevision: project.layout_revision ?? '',
    onSaved: onBlueprintSaved,
    refreshToken: checkToken,
  });
  const blueprintDiagnostics = useMemo(() => blueprint.checkStale ? [] : (
    blueprint.commit?.diagnostics ?? blueprint.preview?.diagnostics ?? blueprint.checked?.diagnostics ?? []
  ), [blueprint.checkStale, blueprint.checked, blueprint.preview, blueprint.commit]);
  const v2Diagnostics = useMemo(() => blueprintDiagnostics.map(toEditorDiagnostic), [blueprintDiagnostics]);

  const log = useCallback((text: string, error = false) => {
    setOutput((lines) => [...lines, { at: Date.now(), text, error }].slice(-200));
  }, []);

  const documents = useTextDocuments({
    path: project.path,
    files: project.files,
    directories: project.directories,
    onLog: log,
    onSaveError: () => setPanel('output'),
  });
  const { tabs, active, drafts, files, directories, conflict } = documents;
  const buildSession = useBuildSession({
    path: project.path,
    onLog: log,
    onReload: () => { void reload().then(() => setCheckToken((value) => value + 1)); },
  });
  const {
    diagnostics: buildDiagnostics, artifacts: buildArtifacts, artifactError: buildArtifactError,
    audit: buildAudit, releaseEligible: buildReleaseEligible, reset: resetBuild,
    running: buildRunning, stage: buildStage, startedAt: buildStartedAt,
  } = buildSession;
  const [target, setTarget] = useState<TargetInspect | null>(null);
  const [targetLoading, setTargetLoading] = useState(false);
  const [targetError, setTargetError] = useState('');
  const targetEpoch = useRef(0);
  const refreshTarget = useCallback(async () => {
    const epoch = ++targetEpoch.current;
    setTargetLoading(true);
    setTargetError('');
    try {
      const result = await studioApi.target.inspect(project.path);
      if (epoch !== targetEpoch.current) return;
      setTarget(result);
    } catch (error) {
      if (epoch !== targetEpoch.current) return;
      setTargetError(error instanceof Error ? error.message : String(error));
    } finally {
      if (epoch === targetEpoch.current) setTargetLoading(false);
    }
  }, [project.path]);
  useEffect(() => {
    targetEpoch.current += 1;
    setTarget(null);
    setTargetError('');
    setTargetLoading(false);
  }, [project.path]);
  const buildElapsed = useElapsed(buildRunning ? buildStartedAt : null);
  useEffect(() => { resetBuild(); }, [project.path, resetBuild]);
  const sourceEditSequence = documents.getEditSequence();
  const sourceSequenceRef = useRef(sourceEditSequence);
  useEffect(() => {
    if (sourceSequenceRef.current === sourceEditSequence) return;
    sourceSequenceRef.current = sourceEditSequence;
    blueprint.refreshSources();
  }, [blueprint.refreshSources, sourceEditSequence]);
  const problems = useMemo(() => [...v2Diagnostics, ...buildDiagnostics], [v2Diagnostics, buildDiagnostics]);
  useEffect(() => { problemIdxRef.current = -1; }, [problems]);

  useEffect(() => {
    setGenerated(project.generated);
    setFunctionCards(project.functions);
  }, [project.generated, project.functions]);
  useEffect(() => { if (newing) newInputRef.current?.focus(); }, [newing]);

  // 诊断由蓝图页的 blueprint.check 提供；索引未就绪时先提示。
  useEffect(() => {
    if (project.index && !project.index.fresh) {
      log(`源码索引构建中：${project.index.pending.length} 个文件待解析。`);
    }
  }, [project, log]);

  const patchDraft = useCallback((name: string, patch: Partial<Draft>) => {
    documents.patch(name, patch);
  }, [documents]);

  const openFile = useCallback(async (name: string): Promise<boolean> => {
    setView('editor');
    const opened = await documents.open(name);
    if (opened) setCursor({ line: 1, col: 1 });
    return opened;
  }, [documents]);

  /** 打开（或激活）文件并跳到指定行列——问题面板与搜索结果共用这一个入口。 */
  const revealInFile = useCallback(async (file: string, line: number, col?: number) => {
    if (!tabs.includes(file) && !(await openFile(file))) return;
    setView('editor');
    documents.activate(file);
    setJump({ file, line, col, token: ++jumpTokenRef.current });
    setCursor({ line, col: col ?? 1 });
  }, [documents, openFile, tabs]);

  const jumpTo = useCallback(async (d: Diagnostic) => {
    if ((d.nodeId || d.linkId) && resolveCanvasTarget(blueprint.modelRef.current, blueprint.editorResolved, d)) {
      setView('blueprint');
      setPanel(null);
      setCanvasFocus({ nodeId: d.nodeId, linkId: d.linkId, token: ++canvasFocusRef.current });
      return;
    }
    if (d.file) {
      await revealInFile(d.file, d.line ?? 1);
      return;
    }
    blueprint.flash('诊断目标已不存在，当前视图未改变。');
    log('无法定位诊断：目标节点或连线已不存在。', true);
  }, [blueprint.modelRef, blueprint.editorResolved, blueprint.flash, log, revealInFile]);

  const saveFile = useCallback((name: string): Promise<void> => documents.save(name), [documents]);

  const blurInspector = useCallback(() => {
    const element = document.activeElement;
    if (element instanceof HTMLElement && element.closest('.bp-props')) element.blur();
  }, []);

  const prepareCommand = useCallback(async (): Promise<(() => boolean) | null> => {
    blurInspector();
    const model = blueprint.modelRef.current;
    const sourceSequence = documents.getEditSequence();
    if (sourceSequenceRef.current !== sourceSequence) {
      sourceSequenceRef.current = sourceSequence;
      blueprint.refreshSources();
    }
    const isFresh = () => blueprint.modelRef.current === model && documents.getEditSequence() === sourceSequence;
    await documents.saveAll();
    const saved = await blueprint.flushSave();
    const source = documents.getSnapshot();
    if (!saved || source.conflict || Object.values(source.drafts).some((draft) => draft.dirty)) {
      blueprint.flash('草稿未保存或存在冲突，本次操作未执行。');
      return null;
    }
    if (!isFresh()) {
      blueprint.flash('等待期间内容已变化，请重新执行操作。');
      return null;
    }
    return isFresh;
  }, [blueprint.flushSave, blueprint.flash, blueprint.modelRef, blueprint.refreshSources, blurInspector, documents.getEditSequence, documents.getSnapshot, documents.saveAll]);

  const saveActive = useCallback(async () => {
    blurInspector();
    if (showBlueprint) await blueprint.flushSave();
    else if (active) await saveFile(active);
  }, [active, blueprint.flushSave, blurInspector, saveFile, showBlueprint]);

  const saveAll = useCallback(async () => {
    blurInspector();
    await documents.saveAll();
    await blueprint.flushSave();
  }, [blueprint.flushSave, blurInspector, documents.saveAll]);

  useEffect(() => registerLeaveGuard(async () => {
    const fresh = await prepareCommand();
    return !!fresh && fresh();
  }), [prepareCommand, registerLeaveGuard]);

  useEffect(() => {
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!blueprint.dirty && !blueprint.saving && !conflict && !Object.values(drafts).some((draft) => draft.dirty)) return;
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [blueprint.dirty, blueprint.saving, conflict, drafts]);

  const closeTab = useCallback((name: string) => {
    const draft = drafts[name];
    if (draft?.dirty && !window.confirm(`${name} 有未保存的修改，确定关闭吗？`)) return;
    const wasActive = active === name;
    documents.close(name);
    if (wasActive) setCursor({ line: 1, col: 1 });
  }, [active, documents, drafts]);

  const createFile = useCallback(() => {
    const name = newName.trim();
    if (!NEW_FILE_RE.test(name)) {
      log(`新建文件失败：${name || '（空）'}。格式应为 src/ 或 board/ 下的 .c/.h，例如 src/app.c`, true);
      return;
    }
    documents.create(name, DEFAULT_NEW[name.endsWith('.c') ? '.c' : '.h']);
    setCursor({ line: 1, col: 1 });
    setNewName('');
    setNewing(false);
  }, [documents, log, newName]);

  const generateNow = useCallback(() => {
    setSideView('tools');
    setSidebarOpen(true);
  }, []);

  const commandPendingRef = useRef(false);
  const [preparingCommand, setPreparingCommand] = useState(false);
  const runManual = useCallback(async (command: 'check' | 'preview' | 'commit' | 'build') => {
    if (commandPendingRef.current || buildRunning || blueprint.busy) return;
    commandPendingRef.current = true;
    setPreparingCommand(true);
    try {
      const fresh = await prepareCommand();
      if (!fresh || !fresh()) return;
      if (command === 'check') await blueprint.runCheck();
      else if (command === 'preview') await blueprint.runPreview();
      else if (command === 'commit') {
        const result = await blueprint.runCommit();
        if (result?.ok) setGenerated(result.generated ?? result.files.map((file) => file.name));
      } else {
        setPanel((current) => current ?? 'output');
        await buildSession.run(fresh);
      }
    } finally {
      commandPendingRef.current = false;
      setPreparingCommand(false);
    }
  }, [blueprint.busy, blueprint.runCheck, blueprint.runCommit, blueprint.runPreview, buildRunning, buildSession.run, prepareCommand]);
  const runBuild = useCallback(() => { void runManual('build'); }, [runManual]);

  const showLibrary = useCallback(() => {
    setSideView('blueprint');
    setSidebarOpen(true);
  }, []);
  const navigateNode = useCallback((id: string) => {
    setView('blueprint');
    setCanvasFocus({ nodeId: id, token: ++canvasFocusRef.current });
  }, []);
  const createNode = useCallback((type: string) => {
    const model = blueprint.modelRef.current;
    const spec = componentTypes.find((item) => item.type === type);
    const result = prepareComponentInsert(model, graphId, type, spec);
    if ('error' in result) { blueprint.flash(result.error); return; }
    void blueprint.applyOperations([{
      op: 'insert_component',
      id: result.id,
      type,
      ...(graphId ? { parent: graphId } : {}),
    }]).then((saved) => {
      if (saved) navigateNode(result.id);
    });
  }, [blueprint.applyOperations, blueprint.flash, blueprint.modelRef, componentTypes, graphId, navigateNode]);
  const enterModule = useCallback((id: string) => {
    setCanvasFocus(null);
    setGraphId(id || undefined);
    setView('blueprint');
  }, []);

  const stepProblem = useCallback((dir: 1 | -1) => {
    const list = problems.filter((d) => d.file || d.nodeId || d.linkId);
    if (!list.length) return;
    problemIdxRef.current = problemIdxRef.current < 0
      ? (dir === 1 ? 0 : list.length - 1)
      : (problemIdxRef.current + dir + list.length) % list.length;
    void jumpTo(list[problemIdxRef.current]);
  }, [problems, jumpTo]);

  const gotoLine = useCallback((line: number) => {
    if (!active) return;
    setJump({ file: active, line, token: ++jumpTokenRef.current });
    setCursor({ line, col: 1 });
  }, [active]);

  const hasProblems = problems.some((d) => d.file || d.nodeId || d.linkId);

  /** 活动栏行为照 VS Code：点非活动图标切换视图，点活动图标收起/展开侧栏。 */
  const toggleSide = useCallback((view: 'explorer' | 'search' | 'blueprint' | 'tools' | 'components') => {
    if (sideView === view && sidebarOpen) setSidebarOpen(false);
    else { setSideView(view); setSidebarOpen(true); }
  }, [sideView, sidebarOpen]);

  const openCanvas = useCallback(() => {
    setView('blueprint');
    setPanel(null);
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
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      setGearOpen(false);
      gearRef.current?.querySelector<HTMLElement>('button')?.focus();
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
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
        if (k === 's') { e.preventDefault(); void saveActive(); return; }
        if (k === 'w') { e.preventDefault(); if (view !== 'editor') setView('editor'); else if (active) closeTab(active); return; }
        if (k === 'b') { e.preventDefault(); setSidebarOpen((v) => !v); return; }
        if (k === 'p') { e.preventDefault(); openQuick('files'); return; }
        // Ctrl+G 在编辑器内聚焦时交给 Monaco 自带的转到行
        if (k === 'g') {
          if (document.activeElement?.closest?.('.monaco-editor')) return;
          e.preventDefault();
          openQuick('goto');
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
  }, [saveActive, closeTab, active, stepProblem, openSearch, openQuick, runBuild, view]);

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
    if (showBlueprint) return [project.name, '蓝图 v2'];
    return active ? [project.name, ...active.split('/')] : [];
  }, [active, project.name, showBlueprint]);
  const langLabel = showBlueprint ? null : !active ? null : active.endsWith('.json') ? 'JSON' : 'C';

  // 编辑类命令经 editorBus 下发给活动编辑器；没有打开文件时置灰
  const edRun = (id: string) => () => getActiveEditor()?.trigger('efw-menu', id, null);
  const hasDirty = tabs.some((t) => drafts[t]?.dirty);
  const menus: MenuDef[] = [
    { label: '文件', items: [
      { label: '新建文件...', kb: 'Ctrl+N', run: () => setNewing(true) },
      { sep: true },
      { label: '打开项目…', run: () => closeProject() },
      { sep: true },
      { label: '保存', kb: 'Ctrl+S', run: () => void saveActive(), disabled: !showBlueprint && !active },
      { label: '全部保存', run: () => void saveAll(), disabled: !hasDirty && !blueprint.dirty },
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
      { label: '蓝图 v2', run: () => openCanvas() },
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
      { label: '转到文件...', kb: 'Ctrl+P', run: () => openQuick('files') },
      { label: '转到行/列...', kb: 'Ctrl+G', run: () => openQuick('goto'), disabled: !active },
      { sep: true },
      { label: '下一个问题', kb: 'F8', run: () => stepProblem(1), disabled: !hasProblems },
      { label: '上一个问题', kb: 'Shift+F8', run: () => stepProblem(-1), disabled: !hasProblems },
    ] },
    { label: '运行', items: [
      { label: '打开生成工具', run: () => void generateNow() },
      { label: '构建', kb: 'F7', run: () => void runBuild() },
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
    <EditorShell>
      <header className="titlebar">
        <MenuBar menus={menus} />
        <div className="command-center" title={project.path}>
          <SearchIcon size={12} />
          <span className="cc-name">{project.name}</span>
        </div>
        <div className="titlebar-right">
          <button className="btn" data-id="switch-project" onClick={() => closeProject()}>切换项目</button>
        </div>
      </header>

      <div className={`body ${sidebarOpen ? '' : 'no-side'}`}>
        <nav className="activitybar" aria-label="活动栏">
          <button className={`act ${sideView === 'blueprint' ? 'active' : ''}`} title="蓝图组件与工程树"
            aria-label="蓝图组件与工程树" data-id="act-blueprint" onClick={() => toggleSide('blueprint')}><DiagramIcon size={24} /></button>
          <button className={`act ${sideView === 'explorer' ? 'active' : ''}`} title="资源管理器"
            aria-label="资源管理器" data-id="act-explorer" onClick={() => toggleSide('explorer')}><FilesIcon size={24} /></button>
          <button className={`act ${sideView === 'search' ? 'active' : ''}`} title="搜索"
            aria-label="搜索" data-id="act-search" onClick={() => toggleSide('search')}><SearchIcon size={24} /></button>
          <button className={`act ${sideView === 'tools' ? 'active' : ''}`} title="检查与构建"
            aria-label="检查与构建" data-id="act-tools" onClick={() => toggleSide('tools')}><DebugRunIcon size={24} /></button>
          <button className={`act ${sideView === 'components' ? 'active' : ''}`} title="组件工坊"
            aria-label="组件工坊" data-id="act-components" onClick={() => toggleSide('components')}><ExtensionsIcon size={24} /></button>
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
            <BlueprintSidebar model={blueprint.model} graphId={graphId} types={componentTypes} onCreate={createNode}
              onNavigate={navigateNode} onEnterModule={enterModule} />
          ) : sideView === 'tools' ? (
            <BlueprintTools path={project.path} blueprint={blueprint} buildRunning={buildRunning || preparingCommand}
              artifacts={buildArtifacts} artifactError={buildArtifactError} audit={buildAudit}
              releaseEligible={buildReleaseEligible} target={target} targetLoading={targetLoading}
              targetError={targetError} onRefreshTarget={() => void refreshTarget()}
              onCheck={() => void runManual('check')} onPreview={() => void runManual('preview')}
              onCommit={() => void runManual('commit')} onBuild={runBuild} />
          ) : sideView === 'components' ? (
            <ComponentWorkshop path={project.path} onChanged={applyCatalog} />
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
          <DocumentTabs
            view={view}
            tabs={tabs}
            active={active}
            drafts={drafts}
            onBlueprint={openCanvas}
            onSelect={(name) => { documents.activate(name); setView('editor'); setCursor({ line: 1, col: 1 }); }}
            onClose={closeTab}
          />
          <EditorBreadcrumbs crumbs={crumbs} />

          <div className="monaco-wrap">
            {conflict && (
              <div className="source-conflict" role="alert" data-id="source-conflict">
                <span>
                  <strong>{conflict.name}</strong> 在磁盘上已被修改：{conflict.message}
                </span>
                <span className="source-conflict-actions">
                  <button className="btn" data-id="source-conflict-reload" onClick={() => void documents.reloadConflict()}>
                    重新载入磁盘版本
                  </button>
                  <button className="btn" data-id="source-conflict-dismiss" onClick={documents.dismissConflict}>
                    保留本地草稿
                  </button>
                </span>
              </div>
            )}
            <div className="editor-view">
            {showBlueprint ? (
              <V2PlanPanel
                path={project.path}
                blueprint={blueprint}
                functions={functionCards}
                files={project.files}
                types={componentTypes}
                resolved={blueprint.editorResolved}
                diagnostics={blueprintDiagnostics}
                graphId={graphId}
                onGraphChange={setGraphId}
                onShowLibrary={showLibrary}
                focusTarget={canvasFocus}
                onFocusHandled={onCanvasFocusHandled}
              />
            ) : active && drafts[active] ? (
              <SourceEditor
                key={active}
                path={active}
                language={languageFor(active)}
                value={drafts[active].content}
                readOnly={isReadOnlyDocument(active)}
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
          </div>

          <BottomPanel
            panel={panel}
            problems={problems}
            output={output}
            checkStatus={blueprint.busy ? '检查处理中' : blueprint.checkStale ? '上次结果已过期' : !blueprint.checked ? '未检查' : blueprint.checked.ok ? '检查通过' : `检查未通过 · ${counts.errors} 错误 · ${counts.warns} 警告`}
            saveStatus={blueprint.saveError ? '未保存 · 保存失败' : blueprint.saving ? '后台保存中' : blueprint.dirty ? '待保存' : '已保存'}
            saveError={blueprint.saveError}
            message={blueprint.saveError || blueprint.resolveError || blueprint.message}
            onRetrySave={() => void blueprint.persist({ model: blueprint.modelRef.current, layout: blueprint.layoutRef.current })}
            layoutWarning={project.layout_error ? `${project.layout_error.code}：${project.layout_error.message}`
              : project.layout_warnings?.map((warning) => typeof warning === 'string' ? warning : warning.message).join('；')}
            onToggle={(next) => setPanel(panel === next ? null : next)}
            onClose={() => setPanel(null)}
            onJump={(diagnostic) => void jumpTo(diagnostic)}
          />
        </section>
      </div>

      <footer className="statusbar">
        <span className="sb-item" data-id="status-problems">
          <ErrorIcon size={13} /> {counts.errors}
          <WarningIcon size={13} /> {counts.warns}
        </span>
        <span className="right">
          {buildRunning && (
            <span className="sb-item" data-id="status-build">
              构建中 · {buildStage ?? '准备'} · {buildElapsed}
            </span>
          )}
          {view !== 'editor' && <span className="sb-item id" data-id="status-file">蓝图 v2</span>}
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
          onOpenFile={(f) => void openFile(f)} onGotoLine={gotoLine} onClose={closeQuick} />
      )}
    </EditorShell>
  );
}
