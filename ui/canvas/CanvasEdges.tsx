import type { CanvasLink } from '../components/v2CanvasModel';

export interface CanvasEdgeGeometry { link: CanvasLink; d: string }

interface Props {
  edges: CanvasEdgeGeometry[];
  selectedLink: string | null;
  onSelect: (id: string) => void;
}

/** Edge rendering is deliberately separate from pointer/state ownership. */
export function CanvasEdges({ edges, selectedLink, onSelect }: Props) {
  return (
    <>
      {edges.map(({ link, d }) => (
        <g
          key={link.id}
          className={`bp-edge is-${link.channel}${selectedLink === link.id ? ' is-selected' : ''}`}
          data-id={`v2-edge-${link.id}`}
          tabIndex={0}
          role="button"
          aria-label={`${link.from.node}.${link.from.port} → ${link.to.node}.${link.to.port}`}
          onFocus={() => onSelect(link.id)}
          onClick={() => onSelect(link.id)}
          onKeyDown={(event) => {
            if (event.key !== 'Enter' && event.key !== ' ') return;
            event.preventDefault();
            onSelect(link.id);
          }}
        >
          <title>{`${link.from.node}.${link.from.port} → ${link.to.node}.${link.to.port}`}</title>
          <path className="bp-edge-hit" d={d} />
          <path className="bp-edge-line" d={d} />
          {link.channel === 'data' && <path className="bp-edge-flow" d={d} />}
        </g>
      ))}
    </>
  );
}
