import type { Draft } from '../sessions/TextDocuments';
import { ChevronRightIcon, CloseIcon, DiagramIcon, fileGlyph } from '../components/icons';

interface Props {
  view: 'blueprint' | 'editor';
  tabs: string[];
  active: string | null;
  drafts: Record<string, Draft>;
  onBlueprint: () => void;
  onSelect: (name: string) => void;
  onClose: (name: string) => void;
}

export function DocumentTabs({ view, tabs, active, drafts, onBlueprint, onSelect, onClose }: Props) {
  return (
    <div className="tabsbar">
      <div className="tabs" role="tablist">
        <div role="tab" aria-selected={view !== 'editor'}
          className={`tab pinned ${view !== 'editor' ? 'active' : ''}`}
          data-id="tab-blueprint" title="蓝图 v2（resolved 端口 + layout 坐标）"
          onClick={onBlueprint}>
          <span className="glyph"><DiagramIcon size={14} /></span>
          <span className="tname">蓝图 v2</span>
        </div>
        {tabs.map((name) => (
          <div key={name} role="tab" aria-selected={view === 'editor' && name === active}
            className={`tab ${view === 'editor' && name === active ? 'active' : ''} ${drafts[name]?.dirty ? 'dirty' : ''}`}
            onClick={() => onSelect(name)}>
            <span className="glyph">{fileGlyph(name, 14)}</span>
            <span className="tname">{name.split('/').pop()}</span>
            {drafts[name]?.dirty && <span className="dirty-dot" aria-label="未保存" />}
            <button className="close" aria-label={`关闭 ${name}`} onClick={(event) => { event.stopPropagation(); onClose(name); }}>
              <CloseIcon size={13} />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}

export function EditorBreadcrumbs({ crumbs }: { crumbs: string[] }) {
  return (
    <div className="breadcrumbs">
      {crumbs.map((crumb, index) => (
        <span key={index} className="crumb">
          {index > 0 && <span className="sep"><ChevronRightIcon size={11} /></span>}
          {index === crumbs.length - 1 && <span className="glyph">{fileGlyph(crumb, 13)}</span>}
          {crumb}
        </span>
      ))}
    </div>
  );
}
