import { useCallback, useEffect, useRef, useState } from 'react';
import Editor from '@monaco-editor/react';
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api';
import '../monaco';
import { getActiveEditor, setActiveEditor } from '../editorBus';
import { parseTemplate, templateSignature } from '../template';

const TYPING_KEYS = new Set(['Enter', 'Tab', 'Backspace', 'Delete']);

export interface EditorMarker { line: number; level: 'error' | 'warn' | 'info'; message: string }
export interface EditorJump { line: number; col?: number; token: number }

export function SourceEditor({ path, language: lang = 'c', value, onChange, readOnly, onRejected, onCursor, markers = [], jump = null }: {
  path: string; language?: 'c' | 'json' | 'plaintext'; value: string; onChange: (value: string) => void;
  readOnly: boolean; onRejected?: () => void; onCursor?: (pos: { line: number; col: number }) => void;
  markers?: EditorMarker[]; jump?: EditorJump | null;
}) {
  const [dark, setDark] = useState(() => matchMedia('(prefers-color-scheme: dark)').matches);
  const editorRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
  const valueRef = useRef(value);
  const rejectedRef = useRef(onRejected);
  const cursorRef = useRef(onCursor);
  const lockedRef = useRef<string | null>(null);
  const editableRef = useRef<{ from: number; to: number }[]>([]);
  const decorationsRef = useRef<string[]>([]);
  const markersRef = useRef(markers);
  const pendingJump = useRef<EditorJump | null>(null);
  valueRef.current = value;
  rejectedRef.current = onRejected;
  cursorRef.current = onCursor;
  markersRef.current = markers;

  const applyMarkers = useCallback((list: EditorMarker[]) => {
    const model = editorRef.current?.getModel();
    if (!model) return;
    monaco.editor.setModelMarkers(model, 'efw', list.map((m) => ({
      startLineNumber: m.line, endLineNumber: m.line, startColumn: 1, endColumn: 10000,
      message: m.message,
      severity: m.level === 'error' ? monaco.MarkerSeverity.Error
        : m.level === 'warn' ? monaco.MarkerSeverity.Warning : monaco.MarkerSeverity.Info,
    })));
  }, []);

  const applyJump = useCallback((j: EditorJump) => {
    const ed = editorRef.current;
    if (!ed) { pendingJump.current = j; return; }
    ed.revealLineInCenter(j.line);
    ed.setPosition({ lineNumber: j.line, column: j.col ?? 1 });
    ed.focus();
  }, []);

  useEffect(() => { applyMarkers(markers); }, [markers, applyMarkers]);
  useEffect(() => { if (jump) applyJump(jump); }, [jump, applyJump]);

  useEffect(() => {
    const media = matchMedia('(prefers-color-scheme: dark)');
    const update = () => setDark(media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);

  const refresh = useCallback((text: string) => {
    const info = parseTemplate(text);
    lockedRef.current = templateSignature(text);
    editableRef.current = info.ok ? info.segments.filter((s) => s.editable) : [{ from: 0, to: text.length }];
    const model = editorRef.current?.getModel();
    if (!model) return;
    const locked = info.ok && info.fixed !== null
      ? info.segments.filter((s) => !s.editable).map((s) => ({
        range: monaco.Range.fromPositions(model.getPositionAt(s.from), model.getPositionAt(s.to)),
        options: { isWholeLine: true, className: 'efw-locked' },
      }))
      : [];
    decorationsRef.current = model.deltaDecorations(decorationsRef.current, locked);
  }, []);

  useEffect(() => {
    decorationsRef.current = [];
    refresh(valueRef.current);
  }, [path, refresh]);

  useEffect(() => { refresh(value); }, [value, refresh]);

  const handleMount = useCallback((editor: monaco.editor.IStandaloneCodeEditor) => {
    editorRef.current = editor;
    setActiveEditor(editor);
    editor.onDidChangeCursorPosition((e) => {
      cursorRef.current?.({ line: e.position.lineNumber, col: e.position.column });
    });
    editor.onKeyDown((e) => {
      const key = e.browserEvent.key;
      const typing = key.length === 1 || TYPING_KEYS.has(key) || ((e.ctrlKey || e.metaKey) && (key === 'v' || key === 'x'));
      if (!typing) return;
      const model = editor.getModel();
      const selection = editor.getSelection();
      if (!model || !selection) return;
      const from = model.getOffsetAt(selection.getStartPosition());
      const to = model.getOffsetAt(selection.getEndPosition());
      if (!editableRef.current.some((r) => from >= r.from && to <= r.to)) {
        e.preventDefault();
        e.stopPropagation();
        rejectedRef.current?.();
      }
    });
    refresh(valueRef.current);
    applyMarkers(markersRef.current);
    if (pendingJump.current) {
      const j = pendingJump.current;
      pendingJump.current = null;
      applyJump(j);
    }
  }, [refresh, applyMarkers, applyJump]);

  useEffect(() => () => {
    // 卸载时若是自己占着总线（同一时刻只有一个活动编辑器），交还
    if (getActiveEditor() !== null && editorRef.current && getActiveEditor() === editorRef.current) setActiveEditor(null);
  }, []);

  const handleChange = useCallback((next: string | undefined) => {
    const text = next ?? '';
    const previous = lockedRef.current;
    const signature = templateSignature(text);
    if (previous !== null && previous !== 'INVALID' && signature !== previous) {
      editorRef.current?.trigger('efw-template', 'undo', null);
      rejectedRef.current?.();
      return;
    }
    refresh(text);
    onChange(text);
  }, [refresh, onChange]);

  return <Editor path={path} language={lang} theme={dark ? 'vs-dark' : 'light'} value={value}
    onMount={handleMount} onChange={handleChange} loading={<div className="empty">正在载入代码编辑器…</div>}
    options={{
      automaticLayout: true,
      fontSize: 14,
      fontFamily: "Consolas, 'Courier New', 'JetBrains Mono', monospace",
      minimap: { enabled: true, renderCharacters: false },
      scrollBeyondLastLine: true,
      renderLineHighlight: 'all',
      smoothScrolling: true,
      padding: { top: 6 },
      readOnly, tabSize: 4, wordWrap: 'off', roundedSelection: false,
      ariaLabel: '源码编辑器',
    }} />;
}
