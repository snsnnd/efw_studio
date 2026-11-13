// codicon 风格的内联 SVG 图标集（16×16，描边跟随 currentColor）。
interface IconProps { size?: number; className?: string }

function S({ size = 16, className, children }: IconProps & { children: React.ReactNode }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.2"
      strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden="true">
      {children}
    </svg>
  );
}

export function FilesIcon(p: IconProps) {
  return <S {...p}><path d="M4.5 3.5h-2a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h7a1 1 0 0 0 1-1v-1" /><rect x="5.5" y="1.5" width="9" height="11" rx="1" /></S>;
}

export function SearchIcon(p: IconProps) {
  return <S {...p}><circle cx="6.5" cy="6.5" r="4" /><path d="M9.7 9.7 13.5 13.5" /></S>;
}

export function SourceControlIcon(p: IconProps) {
  return <S {...p}><circle cx="4" cy="3.5" r="1.7" /><circle cx="4" cy="12.5" r="1.7" /><circle cx="12" cy="8" r="1.7" /><path d="M4 5.2v5.6M5.7 3.9h3.3a1.5 1.5 0 0 1 1.5 1.5v1M5.7 12.1h3.3a1.5 1.5 0 0 0 1.5-1.5v-1" /></S>;
}

export function DebugRunIcon(p: IconProps) {
  return <S {...p}><path d="M4.5 2.8 12.8 8l-8.3 5.2Z" /></S>;
}

export function ExtensionsIcon(p: IconProps) {
  return <S {...p}><rect x="1.8" y="8.3" width="5.4" height="5.4" /><rect x="8.8" y="8.3" width="5.4" height="5.4" /><rect x="5.3" y="1.8" width="5.4" height="5.4" /></S>;
}

export function GearIcon(p: IconProps) {
  return <S {...p}><circle cx="8" cy="8" r="2.4" /><path d="M8 1.5v2.1M8 12.4v2.1M1.5 8h2.1M12.4 8h2.1M3.4 3.4l1.5 1.5M11.1 11.1l1.5 1.5M12.6 3.4l-1.5 1.5M4.9 11.1l-1.5 1.5" /></S>;
}

export function ChevronRightIcon(p: IconProps) {
  return <S {...p}><path d="M6 3.5 10.5 8 6 12.5" /></S>;
}

export function ChevronDownIcon(p: IconProps) {
  return <S {...p}><path d="M3.5 6 8 10.5 12.5 6" /></S>;
}

export function CloseIcon(p: IconProps) {
  return <S {...p}><path d="M4 4l8 8M12 4l-8 8" /></S>;
}

export function NewFileIcon(p: IconProps) {
  return <S {...p}><path d="M9 1.5H4.5a1 1 0 0 0-1 1v11a1 1 0 0 0 1 1h7a1 1 0 0 0 1-1V5Z" /><path d="M9 1.5V5h3.5M6.2 9.8h3.6M8 8v3.6" /></S>;
}

export function RefreshIcon(p: IconProps) {
  return <S {...p}><path d="M13.2 8A5.2 5.2 0 1 1 11.6 4.3" /><path d="M13.4 1.6v3h-3" /></S>;
}

export function FolderIcon(p: IconProps) {
  return <S {...p}><path d="M1.5 3.5h4.2l1.4 1.8h7.4v7.2h-13Z" /></S>;
}

/** 源码文件图标：纸页 + 类型字母（C / H / { }），颜色来自 tokens。 */
export function FileGlyph({ letter, color, size = 16 }: { letter: string; color: string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <path d="M9.5 1.5H4.5a1 1 0 0 0-1 1v11a1 1 0 0 0 1 1h7a1 1 0 0 0 1-1V4.5l-3-3Z" stroke="currentColor" strokeWidth="1" />
      <path d="M9.5 1.5v3h3" stroke="currentColor" strokeWidth="1" />
      <text x="8" y="12.4" textAnchor="middle" fontSize={letter.length > 1 ? 5 : 6.5} fontWeight="700"
        fill={color} fontFamily="var(--mono)">{letter}</text>
    </svg>
  );
}

export function ErrorIcon(p: IconProps) {
  return <S {...p}><circle cx="8" cy="8" r="6" /><path d="M5.9 5.9l4.2 4.2M10.1 5.9l-4.2 4.2" /></S>;
}

export function WarningIcon(p: IconProps) {
  return <S {...p}><path d="M8 2.2 14.4 13.4H1.6Z" /><path d="M8 6.4v3.2M8 11.6v.01" /></S>;
}

export function DiagramIcon(p: IconProps) {
  return <S {...p}><circle cx="4" cy="8" r="2.6" /><circle cx="12" cy="4.5" r="2.2" /><circle cx="12" cy="11.5" r="2.2" /><path d="M6.6 7.1 9.9 5.3M6.6 8.9 9.9 10.7" /></S>;
}

/** 文件类型图标（VS Code Seti 配色的字母页图标）。 */
export function fileGlyph(name: string, size = 16) {
  if (name.endsWith('.json')) return <FileGlyph letter="{}" color="var(--icon-json)" size={size} />;
  if (name.endsWith('.h')) return <FileGlyph letter="H" color="var(--icon-h)" size={size} />;
  if (name.endsWith('.c')) return <FileGlyph letter="C" color="var(--icon-c)" size={size} />;
  return <FileGlyph letter="" color="var(--fg-dim, #9d9d9d)" size={size} />;
}
