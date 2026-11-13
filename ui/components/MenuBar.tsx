import { useEffect, useRef, useState } from 'react';

export interface MenuItem { label?: string; kb?: string; run?: () => void; disabled?: boolean; sep?: boolean }
export interface MenuDef { label: string; items: MenuItem[] }

/** VS Code 式菜单栏：点击展开、悬停切换、点外/Esc 关闭。 */
export function MenuBar({ menus }: { menus: MenuDef[] }) {
  const [open, setOpen] = useState<number | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (open === null) return;
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(null);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(null); };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  return (
    <div className="menubar" ref={rootRef} role="menubar" data-id="menubar">
      {menus.map((m, i) => (
        <div key={m.label} className="menu-wrap">
          <button className={`menu-title ${open === i ? 'open' : ''}`} data-id={`menu-${m.label}`}
            aria-haspopup="menu" aria-expanded={open === i}
            onClick={() => setOpen(open === i ? null : i)}
            onMouseEnter={() => { if (open !== null && open !== i) setOpen(i); }}>
            {m.label}
          </button>
          {open === i && (
            <div className="menu-dropdown" role="menu">
              {m.items.map((it, j) => it.sep
                ? <div key={j} className="menu-sep" />
                : (
                  <button key={j} className={`menu-item-row ${it.disabled ? 'disabled' : ''}`} role="menuitem"
                    data-id={`menu-${m.label}-${it.label}`} disabled={it.disabled}
                    onClick={() => { setOpen(null); it.run?.(); }}>
                    <span>{it.label}</span>
                    {it.kb && <span className="kb">{it.kb}</span>}
                  </button>
                ))}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
