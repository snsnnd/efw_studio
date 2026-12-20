import { ChevronDownIcon, ErrorIcon, WarningIcon } from '../components/icons';
import type { Diagnostic } from '../types';

interface OutputLine { at: number; text: string; error?: boolean }
interface Props {
  panel: 'problems' | 'output' | null;
  problems: Diagnostic[];
  output: OutputLine[];
  onToggle: (panel: 'problems' | 'output') => void;
  onClose: () => void;
  onJump: (diagnostic: Diagnostic) => void;
  checkStatus: string;
  saveStatus: string;
  saveError: string;
  message: string;
  onRetrySave: () => void;
  layoutWarning?: string;
}

export function BottomPanel({ panel, problems, output, onToggle, onClose, onJump,
  checkStatus, saveStatus, saveError, message, onRetrySave, layoutWarning }: Props) {
  return (
    <div className="panel">
      <div className="panel-head">
        <button className={`panel-tab ${panel === 'problems' ? 'active' : ''}`} data-id="tab-problems"
          onClick={() => onToggle('problems')}>
          问题{problems.length ? <span data-id="problems-count">{problems.length}</span> : null}
        </button>
        <button className={`panel-tab ${panel === 'output' ? 'active' : ''}`} data-id="tab-output"
          onClick={() => onToggle('output')}>输出</button>
        <span className="blueprint-bottom-status" data-id="v2-check-state">{checkStatus}</span>
        <span className={`blueprint-save-status${saveError ? ' is-error' : ''}`} data-id="v2-save-state" title={saveError || undefined}>
          <span>{saveStatus}</span>
        </span>
        {saveError && <button className="btn" data-id="v2-retry-save" onClick={onRetrySave}>重试保存</button>}
        {message && <span className="blueprint-bottom-status" data-id="v2-canvas-message" role="status" title={message}>{message}</span>}
        {layoutWarning && <span className="blueprint-bottom-status" data-id="v2-layout-warning" title={layoutWarning}>布局提示</span>}
        <span className="right">
          <button title="收起面板" aria-label="收起面板" data-id="panel-close" onClick={onClose}><ChevronDownIcon size={15} /></button>
        </span>
      </div>
      {panel === 'problems' && (
        <div className="panel-body" data-id="problems-body">
          {problems.length === 0
            ? <p className="empty-hint">{checkStatus === '检查通过' ? '没有问题。蓝图检查通过。' : `${checkStatus}；准备好后可手动检查蓝图。`}</p>
            : problems.map((diagnostic, index) => (
                <div key={index} className={`diag-row ${diagnostic.level} ${diagnostic.file || diagnostic.nodeId || diagnostic.linkId ? 'clickable' : ''}`} title={diagnostic.hint}
                  data-id={diagnostic.file || diagnostic.nodeId || diagnostic.linkId ? `problem-${index}` : undefined}
                  role={diagnostic.file || diagnostic.nodeId || diagnostic.linkId ? 'button' : undefined}
                  tabIndex={diagnostic.file || diagnostic.nodeId || diagnostic.linkId ? 0 : undefined}
                  onClick={() => onJump(diagnostic)}
                  onKeyDown={(event) => {
                    if (event.key !== 'Enter' && event.key !== ' ') return;
                    event.preventDefault();
                    onJump(diagnostic);
                  }}>
                  <span className="lvl">{diagnostic.level === 'error' ? <ErrorIcon size={14} /> : diagnostic.level === 'warn' ? <WarningIcon size={14} /> : 'ℹ'}</span>
                  <span className="msg">{diagnostic.message}</span>
                  <span className="at">{diagnostic.at}</span>
                </div>
              ))}
        </div>
      )}
      {panel === 'output' && (
        <div className="panel-body" data-id="output-body">
          {output.length === 0
            ? <p className="empty-hint">暂无输出。</p>
            : output.map((line, index) => (
              <div key={index} className={`out-line ${line.error ? 'error' : ''}`}>
                <span className="ts">{new Date(line.at).toLocaleTimeString('zh-CN', { hour12: false })}</span>{line.text}
              </div>
            ))}
        </div>
      )}
    </div>
  );
}
