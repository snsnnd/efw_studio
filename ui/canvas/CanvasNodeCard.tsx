import type { KeyboardEvent as ReactKeyboardEvent, MouseEvent as ReactMouseEvent } from 'react';
import { NODE_HEAD, NODE_ROW, NODE_W, nodeHeight, type CanvasNode, type CanvasPort } from '../components/v2CanvasModel';

interface Props {
  node: CanvasNode;
  selected: boolean;
  onMouseDown: (event: ReactMouseEvent<SVGGElement>, node: CanvasNode) => void;
  onDoubleClick: () => void;
  onStartLink: (event: ReactMouseEvent<SVGCircleElement>, node: CanvasNode, port: CanvasPort) => void;
  onPortDoubleClick: (
    event: ReactMouseEvent<SVGCircleElement>, node: CanvasNode, port: CanvasPort, direction: 'in' | 'out',
  ) => void;
  pendingPort?: string;
  onActivate: () => void;
  onMove: (dx: number, dy: number) => void;
}

/** Conservative SVG text sizing reserves space for wide glyphs without DOM measurement. */
function truncateLabel(value: string, maxWidth: number, fontSize: number): string {
  const glyphWidth = (glyph: string) => (
    (glyph.codePointAt(0) ?? 0) > 255 || 'MWmw@%&'.includes(glyph) ? fontSize : fontSize * 0.7
  );
  const glyphs = Array.from(value);
  if (glyphs.reduce((width, glyph) => width + glyphWidth(glyph), 0) <= maxWidth) return value;
  let width = 0;
  let result = '';
  for (const glyph of glyphs) {
    width += glyphWidth(glyph);
    if (width > maxWidth - fontSize) break;
    result += glyph;
  }
  return `${result}…`;
}

function portTitle(port: CanvasPort): string {
  const lines = [port.label || port.name];
  if (port.description) lines.push(port.description);
  lines.push(`${port.channel === 'data' ? '数据' : '事件'} · ${port.valueType}${port.required ? ' · 必需' : ''}`);
  return lines.join('\n');
}

/** SVG node card; it owns no graph state and only emits pointer intent. */
export function CanvasNodeCard({
  node, selected, onMouseDown, onDoubleClick, onStartLink, onPortDoubleClick, pendingPort, onActivate, onMove,
}: Props) {
  const height = nodeHeight(node);
  const hasStatus = node.errorCount > 0 || node.warnCount > 0;
  const statusLabel = `错误 ${node.errorCount} · 警告 ${node.warnCount}`;
  const badgeCount = node.errorCount > 0 ? node.errorCount : node.warnCount;
  const portLabelWidth = NODE_W / 2 - 16;
  const onKeyDown = (event: ReactKeyboardEvent<SVGGElement>) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      onActivate();
      return;
    }
    const step = event.shiftKey ? 10 : 1;
    if (event.key === 'ArrowLeft') onMove(-step, 0);
    else if (event.key === 'ArrowRight') onMove(step, 0);
    else if (event.key === 'ArrowUp') onMove(0, -step);
    else if (event.key === 'ArrowDown') onMove(0, step);
    else return;
    event.preventDefault();
  };
  return (
    <g
      className={`bp-node ${selected ? 'is-selected' : ''}`}
      data-id={`v2-node-${node.id}`}
      tabIndex={0}
      role="button"
      aria-label={`${node.label}（${node.id}） · ${node.type}${hasStatus ? ` · ${statusLabel}` : ''}`}
      transform={`translate(${node.x} ${node.y})`}
      onFocus={onActivate}
      onKeyDown={onKeyDown}
      onMouseDown={(event) => onMouseDown(event, node)}
      onDoubleClick={onDoubleClick}
    >
      <title>{[
        `${node.label} · ${node.type}`,
        node.description,
        node.id,
        hasStatus ? statusLabel : '',
      ].filter(Boolean).join('\n')}</title>
      <rect className="bp-card" width={NODE_W} height={height} rx={7} />
      <rect className="bp-card-head" width={NODE_W} height={NODE_HEAD} rx={7} />
      <text className="bp-node-title" x={10} y={20}>
        <title>{node.label}</title>
        {truncateLabel(node.label, NODE_W - (hasStatus ? 44 : 20), 13)}
      </text>
      <text className="bp-node-type" x={10} y={36}>
        <title>{node.type}</title>
        {truncateLabel(node.type, NODE_W - 20, 11)}
      </text>
      {hasStatus && (
        <g data-id={`v2-node-badge-${node.id}`} role="img" aria-label={statusLabel}>
          <title>{statusLabel}</title>
          <circle cx={NODE_W - 16} cy={16} r={10} className={node.errorCount > 0 ? 'v2-badge error' : 'v2-badge warn'} />
          <text className="v2-badge-text" x={NODE_W - 16} y={16} textAnchor="middle" dominantBaseline="central">
            {badgeCount > 99 ? '99+' : badgeCount}
          </text>
        </g>
      )}
      {node.inputs.map((port, index) => (
        <g key={`in-${port.name}`} className="v2-port-row">
          <title>{portTitle(port)}</title>
          <text className="bp-port-label" x={10} y={NODE_HEAD + index * NODE_ROW + NODE_ROW / 2 + 4}>
            {truncateLabel(port.label, portLabelWidth, 11)}
          </text>
          <circle
            className={`bp-port-dot is-${port.channel}`}
            cx={0}
            cy={NODE_HEAD + index * NODE_ROW + NODE_ROW / 2}
            r={4.5}
            data-v2-port={`in|${node.id}|${port.name}|${port.channel}`}
            onDoubleClick={(event) => onPortDoubleClick(event, node, port, 'in')}
          >
            <title>{portTitle(port)}</title>
          </circle>
        </g>
      ))}
      {node.outputs.map((port, index) => (
        <g key={`out-${port.name}`} className="v2-port-row">
          <title>{portTitle(port)}</title>
          <text className="bp-port-label out" x={NODE_W - 10} y={NODE_HEAD + index * NODE_ROW + NODE_ROW / 2 + 4}>
            {truncateLabel(port.label, portLabelWidth, 11)}
          </text>
          <circle
            className={`bp-port-dot is-${port.channel} is-source${pendingPort === port.name ? ' is-link-source' : ''}`}
            cx={NODE_W}
            cy={NODE_HEAD + index * NODE_ROW + NODE_ROW / 2}
            r={4.5}
            data-v2-port={`out|${node.id}|${port.name}|${port.channel}`}
            onMouseDown={(event) => onStartLink(event, node, port)}
            onDoubleClick={(event) => onPortDoubleClick(event, node, port, 'out')}
          >
            <title>{portTitle(port)}</title>
          </circle>
        </g>
      ))}
      <text className="bp-node-meta" x={10} y={height - 10}>
        <title>{node.id}</title>
        {truncateLabel(node.id, NODE_W - 20, 11)}
      </text>
    </g>
  );
}
