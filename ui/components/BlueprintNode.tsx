import type { MouseEvent } from 'react';
import { CATEGORY_COLOR, categoryOf, type ComponentContract, type PortChannel } from '../registry';
import type { ComponentLink, ComponentNode } from '../types';
import {
  cardHeight,
  cardWidth,
  displayName,
  nodeSummary,
  orderedPorts,
  portTitle,
  PORT_R,
  portPos,
  rowHeight,
  textLines,
  PORT_TOP,
} from './blueprintGeometry';

export function BlueprintNode({
  node,
  contract,
  components,
  links,
  selected,
  dimmed,
  locked,
  draggingChannel,
  onNodeMouseDown,
  onEnterModule,
  onStartLink,
}: {
  node: ComponentNode;
  contract: ComponentContract;
  components: ComponentNode[];
  links: ComponentLink[];
  selected: boolean;
  dimmed: boolean;
  locked: boolean;
  draggingChannel?: PortChannel;
  onNodeMouseDown: (event: MouseEvent<SVGGElement>, node: ComponentNode) => void;
  onEnterModule: (id: string) => void;
  onStartLink: (event: MouseEvent<SVGCircleElement>, node: ComponentNode, port: ComponentContract['outputs'][number]) => void;
}) {
  const width = cardWidth(node, contract, components);
  const gap = rowHeight(node, contract, components);
  const height = cardHeight(node, contract, components);
  const inputs = orderedPorts(node, contract, 'inputs', components, links);
  const outputs = orderedPorts(node, contract, 'outputs', components, links);
  const color = CATEGORY_COLOR[categoryOf(node.type)];
  const summary = nodeSummary(node, contract, components);

  return (
    <g
      transform={`translate(${node.x ?? 0} ${node.y ?? 0})`}
      data-id={`bp-node-${node.id}`}
      className={`bp-node${selected ? ' is-selected' : ''}${dimmed ? ' is-dimmed' : ''}`}
      onDoubleClick={() => { if (node.type === 'module' && !locked) onEnterModule(node.id); }}
      onMouseDown={(event) => onNodeMouseDown(event, node)}
    >
      <rect className="bp-card" width={width} height={height} rx={7} style={{ stroke: color }} />
      <rect className="bp-card-head" width={width} height={50} rx={7} style={{ fill: color }} />
      <text className="bp-node-title" x={12} y={20}>{textLines(displayName(node, contract), width, 1)[0]}</text>
      <text className="bp-node-type" x={12} y={38}>{contract.label}</text>
      {node.type === 'module' && <text className="bp-node-sub" x={width - 12} y={20} textAnchor="end">双击进入</text>}
      <text className="bp-node-meta" x={12} y={PORT_TOP - 14}>{textLines(summary, width, 1)[0]}</text>
      {inputs.map((port, index) => (
        <g key={port.name} className="bp-port">
          <circle
            data-port={`${node.id}|in|${index}|${port.name}|${port.channel}`}
            aria-label={portTitle(port, 'in')}
            cx={0}
            cy={PORT_TOP + index * gap}
            r={PORT_R}
            className={`bp-port-dot is-${port.channel}${draggingChannel === port.channel ? ' is-target' : ''}`}
          >
            <title>{portTitle(port, 'in')}</title>
          </circle>
          <text className="bp-port-label" x={12} y={PORT_TOP + 4 + index * gap}>
            {textLines(port.label, width).map((line, lineIndex) => <tspan key={lineIndex} x={12} dy={lineIndex ? 13 : 0}>{line}</tspan>)}
          </text>
        </g>
      ))}
      {outputs.map((port, index) => (
        <g key={port.name} className="bp-port">
          <circle
            data-port={`${node.id}|out|${index}|${port.name}|${port.channel}`}
            aria-label={portTitle(port, 'out')}
            cx={width}
            cy={PORT_TOP + index * gap}
            r={PORT_R}
            className={`bp-port-dot is-${port.channel}${draggingChannel ? ' is-source' : ''}`}
            onMouseDown={(event) => {
              if (!locked) onStartLink(event, node, port);
            }}
          >
            <title>{portTitle(port, 'out')}</title>
          </circle>
          <text className="bp-port-label out" x={width - 12} y={PORT_TOP + 4 + index * gap}>
            {textLines(port.label, width).map((line, lineIndex) => <tspan key={lineIndex} x={width - 12} dy={lineIndex ? 13 : 0}>{line}</tspan>)}
          </text>
        </g>
      ))}
    </g>
  );
}
