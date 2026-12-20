import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react';

export interface MenuItem { label?: string; kb?: string; run?: () => void; disabled?: boolean; sep?: boolean }
export interface MenuDef { label: string; items: MenuItem[] }

/** VS Code 式菜单栏：点击展开、悬停切换、方向键导航、Esc 关闭并恢复焦点。 */
export function MenuBar({ menus }: { menus: MenuDef[] }) {
  const [open, setOpen] = useState<number | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const dropdownRef = useRef<HTMLDivElement | null>(null);
  const restoreRef = useRef<HTMLElement | null>(null);

  const close = (restoreFocus = true) => {
    setOpen(null);
    if (restoreFocus) restoreRef.current?.focus?.();
    restoreRef.current = null;
  };

  const openAt = (index: number) => {
    if (open === null) restoreRef.current = document.activeElement as HTMLElement | null;
    setOpen(index);
  };

  useEffect(() => {
    if (open === null) return;
    dropdownRef.current?.querySelector<HTMLElement>('[role="menuitem"]:not(:disabled)')?.focus();
  }, [open]);

  useEffect(() => {
    if (open === null) return;
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) close(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') close(); };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const onMenuKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('[role="menuitem"]:not(:disabled)'));
    if (items.length === 0) return;
    const index = items.indexOf(document.activeElement as HTMLElement);
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      items[(index + 1 + items.length) % items.length].focus();
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      items[(index - 1 + items.length) % items.length].focus();
    } else if (event.key === 'Home') {
      event.preventDefault();
      items[0].focus();
    } else if (event.key === 'End') {
      event.preventDefault();
      items[items.length - 1].focus();
    } else if (event.key === 'Tab') {
      close(false);
    }
  };

  return (
    <div className="menubar" ref={rootRef} role="menubar" data-id="menubar">
      {menus.map((m, i) => (
        <div key={m.label} className="menu-wrap">
          <button className={`menu-title ${open === i ? 'open' : ''}`} data-id={`menu-${m.label}`}
            aria-haspopup="menu" aria-expanded={open === i}
            onClick={() => (open === i ? close() : openAt(i))}
            onKeyDown={(event) => {
              if (event.key === 'ArrowDown' || event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                openAt(i);
              }
            }}
            onMouseEnter={() => { if (open !== null && open !== i) openAt(i); }}>
            {m.label}
          </button>
          {open === i && (
            <div className="menu-dropdown" role="menu" ref={dropdownRef} onKeyDown={onMenuKeyDown}>
              {m.items.map((it, j) => it.sep
                ? <div key={j} className="menu-sep" />
                : (
                  <button key={j} className={`menu-item-row ${it.disabled ? 'disabled' : ''}`} role="menuitem"
                    data-id={`menu-${m.label}-${it.label}`} disabled={it.disabled}
                    onClick={() => { close(false); it.run?.(); }}>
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
