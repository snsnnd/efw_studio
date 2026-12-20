import type { V2Diagnostic } from '../types';
import { ErrorIcon, WarningIcon } from '../components/icons';

interface Props {
  diagnostics: V2Diagnostic[];
  onNavigate: (diagnostic: V2Diagnostic) => void;
}

export function BlueprintDiagnostics({ diagnostics, onNavigate }: Props) {
  if (diagnostics.length === 0) return <p className="v2-hint">暂无诊断。</p>;
  return (
    <div className="v2-diagnostics" data-id="v2-diagnostics">
      {diagnostics.map((item) => {
        const actionable = !!(item.node_id || item.link_id || item.file);
        return (
          <div key={item.id} className={`diag-row ${item.level}${actionable ? ' clickable' : ''}`}
            data-id={`v2-diagnostic-${item.id}`} title={item.hint}
            role={actionable ? 'button' : undefined} tabIndex={actionable ? 0 : undefined}
            onClick={actionable ? () => onNavigate(item) : undefined}
            onKeyDown={actionable ? (event) => {
              if (event.key !== 'Enter' && event.key !== ' ') return;
              event.preventDefault();
              onNavigate(item);
            } : undefined}>
            <span className="lvl" aria-label={item.level}>
              {item.level === 'error' ? <ErrorIcon size={14} /> : item.level === 'warn' ? <WarningIcon size={14} /> : 'i'}
            </span>
            <span className="msg">{item.message}</span>
            <span className="at">{item.code}{item.reason ? ` · ${item.reason}` : ''}</span>
          </div>
        );
      })}
    </div>
  );
}
