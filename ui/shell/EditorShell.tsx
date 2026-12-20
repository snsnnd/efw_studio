import type { ReactNode } from 'react';

interface Props { children: ReactNode }

/** Stable workbench frame; domain panels remain composable children. */
export function EditorShell({ children }: Props) {
  return <div className="shell" data-id="editor">{children}</div>;
}
