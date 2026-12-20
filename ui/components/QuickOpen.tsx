import { useEffect, useMemo, useRef, useState } from 'react';
import { fileGlyph } from './icons';

/** VS Code 快速打开：Ctrl+P 按名称找文件，输入 `:` 前缀（或 Ctrl+G）转到行。 */
export function QuickOpen({ mode, files, projectName, onOpenFile, onGotoLine, onClose }: {
  mode: 'files' | 'goto';
  files: string[];
  projectName: string;
  onOpenFile: (name: string) => void;
  onGotoLine: (line: number) => void;
  onClose: () => void;
}) {
  const [query, setQuery] = useState('');
  const [sel, setSel] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    inputRef.current?.focus();
    return () => previous?.focus?.();
  }, []);

  const gotoMode = mode === 'goto' || query.startsWith(':');
  const lineValue = Number(query.replace(/^:/, '').trim());
  const list = useMemo(() => {
    if (gotoMode) return [];
    const all = ['efw.json', ...files];
    const q = query.trim().toLowerCase();
    return (q ? all.filter((f) => f.toLowerCase().includes(q)) : all).slice(0, 9);
  }, [query, files, gotoMode]);

  const commit = () => {
    if (gotoMode) {
      if (Number.isInteger(lineValue) && lineValue >= 1) onGotoLine(lineValue);
      onClose();
      return;
    }
    const pick = list[Math.min(sel, list.length - 1)];
    if (pick) { onOpenFile(pick); onClose(); }
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') { e.preventDefault(); onClose(); }
    else if (e.key === 'Enter') { e.preventDefault(); commit(); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); setSel((s) => Math.min(s + 1, Math.max(list.length - 1, 0))); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setSel((s) => Math.max(s - 1, 0)); }
  };

  return (
    <>
      <div className="quick-open-backdrop" onClick={onClose} />
      <div className="quick-open" data-id="quick-open">
        <input ref={inputRef} value={query} aria-label="快速打开"
          placeholder={mode === 'goto' ? '转到行，例如 42' : '按名称打开文件，输入 : 前缀转到行'}
          onChange={(e) => { setQuery(e.target.value); setSel(0); }} onKeyDown={onKeyDown} />
        <div className="list">
          {gotoMode ? (
            Number.isInteger(lineValue) && lineValue >= 1
              ? <div className="qo-row selected" onClick={commit}>转到行 {lineValue}</div>
              : <div className="qo-row dim">输入要跳转的行号</div>
          ) : list.length === 0 ? (
            <div className="qo-row dim">没有匹配的文件</div>
          ) : list.map((f, i) => (
            <div key={f} className={`qo-row ${i === sel ? 'selected' : ''}`} data-id={`qo-${f}`}
              onMouseEnter={() => setSel(i)} onClick={() => { onOpenFile(f); onClose(); }}>
              {fileGlyph(f, 14)}
              <span>{f.split('/').pop()}</span>
              <span className="path">{projectName}/{f}</span>
            </div>
          ))}
        </div>
      </div>
    </>
  );
}
