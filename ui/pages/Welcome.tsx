import { useState } from 'react';
import { FolderIcon, NewFileIcon } from '../components/icons';
import { isDesktop, pickDirectory } from '../rpc';
import { forgetRecent, useStore, type RecentProject } from '../store';

const NAME_RE = /^[a-z][a-z0-9_]{0,23}$/;

export function Welcome() {
  const { open, importProject, create, busy, error, recent } = useStore();
  const [recentList, setRecentList] = useState<RecentProject[]>(() => recent());
  const [path, setPath] = useState('');

  const name = path.split(/[\\/]/).filter(Boolean).pop() ?? '';
  const valid = NAME_RE.test(name);
  // 绝对路径：POSIX 的 /…、Windows 的 C:\… 与 UNC 的 \\…
  const absolute = /^\//.test(path) || /^[A-Za-z]:[\\/]/.test(path) || /^\\\\/.test(path);

  const pick = () => { void pickDirectory().then((dir) => { if (dir) setPath(dir); }); };
  const forget = (p: string) => { forgetRecent(p); setRecentList(recent()); };

  return (
    <div className="welcome" data-id="welcome">
      <div className="inner">
        <h1>EFW Studio</h1>
        <p className="tagline">轻量而强大的嵌入式 C 源代码编辑器</p>

        <div className="welcome-cols">
          <div className="welcome-col">
            <h2>开始</h2>
            <div className="path-row">
              <input className="input" data-id="project-path" placeholder="项目目录或 .ioc/.uvprojx，例如 D:\\STM32\\Projects\\demo"
                value={path} onChange={(e) => setPath(e.target.value)} aria-label="项目目录" />
              {isDesktop() && <button className="btn" data-id="browse" onClick={pick}>浏览…</button>}
            </div>
            <button className="btn primary" data-id="open" disabled={busy || !path}
              onClick={() => void open(path)}>
              <FolderIcon size={14} /> 打开项目…
            </button>
            {' '}
            <button className="btn" data-id="import-stm32" disabled={busy || !path}
              onClick={() => void importProject(path)}>
              <FolderIcon size={14} /> 导入 STM32…
            </button>
            {' '}
            <button className="btn" data-id="create" disabled={busy || !path || !absolute || !valid}
              title={!path ? '先填项目目录'
                : !absolute ? '需要绝对路径，例如 /home/me/apps/blink_demo'
                  : !valid ? '目录名将作为项目标识：小写字母开头，只含小写字母、数字与下划线（最长 24）' : ''}
              onClick={() => void create(path, name)}>
              <NewFileIcon size={14} /> 新建项目…
            </button>
            {path && !valid && (
              <p className="hint sub">新建时目录名将作为项目标识：小写字母开头，只含小写字母、数字与下划线（最长 24）。打开已有项目不受此限制。</p>
            )}
            {error && <p className="err-text" role="alert">{error}</p>}
          </div>

          <div className="welcome-col">
            <h2>最近</h2>
            {recentList.length === 0
              ? <p className="empty-hint">你还没有打开过项目</p>
              : (
                <ul>
                  {recentList.map((item) => (
                    <li key={item.path}>
                      <button className="wl-row" disabled={busy} onClick={() => void open(item.path)}>
                        <span className="glyph"><FolderIcon size={15} /></span>
                        <span className="name">{item.name}</span>
                        <span className="path" title={item.path}>{item.path}</span>
                        <span className="forget" role="button" aria-label={`忘记 ${item.name}`} title="从最近列表移除"
                          onClick={(e) => { e.stopPropagation(); forget(item.path); }}>
                          ×
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
          </div>
        </div>
      </div>
    </div>
  );
}
