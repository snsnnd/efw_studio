import { useCallback, useEffect, useRef, useState } from 'react';
import { fileGlyph } from './icons';
import { call } from '../rpc';
import type { SearchResult } from '../types';

/** 活动栏"搜索"视图：全项目文本搜索，结果按文件分组，点击跳转到行/列。 */
export function SearchView({ projectPath, autoFocus, onJump }: {
  projectPath: string;
  autoFocus?: boolean;
  onJump: (file: string, line: number, col: number) => void;
}) {
  const [query, setQuery] = useState('');
  const [useRegex, setUseRegex] = useState(false);
  const [caseSensitive, setCaseSensitive] = useState(false);
  const [results, setResults] = useState<SearchResult | null>(null);
  const [searched, setSearched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const seqRef = useRef(0);

  const run = useCallback(async (q: string, rx: boolean, cs: boolean) => {
    const seq = ++seqRef.current;
    if (!q.trim()) { setResults(null); setSearched(false); setError(null); return; }
    setBusy(true);
    setError(null);
    try {
      const info = await call<SearchResult>('project.search', { path: projectPath, query: q, regex: rx, case_sensitive: cs });
      if (seq === seqRef.current) { setResults(info); setSearched(true); }
    } catch (e) {
      if (seq === seqRef.current) { setResults({ files: [], total: 0, truncated: false }); setSearched(true); setError((e as Error).message); }
    } finally {
      if (seq === seqRef.current) setBusy(false);
    }
  }, [projectPath]);

  // 输入防抖自动搜索；Enter 立即搜
  useEffect(() => {
    const t = window.setTimeout(() => void run(query, useRegex, caseSensitive), 300);
    return () => window.clearTimeout(t);
  }, [query, useRegex, caseSensitive, run]);

  const highlight = (text: string, col: number, len: number) => (
    <>
      {text.slice(0, col - 1)}
      <mark>{text.slice(col - 1, col - 1 + len)}</mark>
      {text.slice(col - 1 + len)}
    </>
  );

  return (
    <div className="search-view" data-id="search-view">
      <div className="search-box">
        <input autoFocus={autoFocus} value={query} aria-label="搜索"
          placeholder="搜索（Enter 立即搜）"
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); void run(query, useRegex, caseSensitive); } }} />
        <button className={`opt ${useRegex ? 'on' : ''}`} title="使用正则表达式" aria-pressed={useRegex}
          onClick={() => setUseRegex((v) => !v)}>.*</button>
        <button className={`opt ${caseSensitive ? 'on' : ''}`} title="区分大小写" aria-pressed={caseSensitive}
          onClick={() => setCaseSensitive((v) => !v)}>Aa</button>
      </div>

      {error && <p className="err-text search-err">{error}</p>}
      {busy && <p className="empty-hint">搜索中…</p>}
      {!busy && !searched && <p className="empty-hint">输入关键词，搜索 efw.json 与 src/、board/ 下的全部源码。</p>}
      {!busy && searched && results && results.total === 0 && !error && <p className="empty-hint">没有结果。</p>}
      {!busy && searched && results && results.total > 0 && (
        <>
          <p className="search-summary">{results.total} 个结果，位于 {results.files.length} 个文件{results.truncated ? '（结果已截断）' : ''}</p>
          <div className="search-results">
            {results.files.map((g) => (
              <div key={g.name}>
                <div className="search-file">
                  {fileGlyph(g.name, 14)}
                  <span className="name">{g.name.split('/').pop()}</span>
                  <span className="dir">{g.name.includes('/') ? g.name.slice(0, g.name.lastIndexOf('/')) : ''}</span>
                  <span className="count">{g.matches.length}</span>
                </div>
                {g.matches.map((m) => (
                  <button key={m.line} className="search-match" data-id={`match-${g.name}-${m.line}`}
                    onClick={() => onJump(g.name, m.line, m.col)}>
                    <span className="ln">{m.line}</span>
                    <span className="text">{highlight(m.text, m.col, m.len)}</span>
                  </button>
                ))}
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
