import type { FunctionSymbol, V2FunctionBinding, V2ModelComponent, V2ResolvedNode } from '../types';
import { getPropertySpecs, type NodeTypeSpec, type PropertyKind, type PropertySpec } from '../registry/ComponentRegistry';
import { BindingEditor, type BindingPhase } from './BindingEditor';
import type { CanvasNode } from '../components/v2CanvasModel';

interface Props {
  node: CanvasNode;
  component: V2ModelComponent;
  typeSpec?: NodeTypeSpec;
  resolvedNode: V2ResolvedNode | undefined;
  functions: FunctionSymbol[];
  files: string[];
  path: string;
  moduleSourceDir: string;
  bindingSpec?: import('../registry/ComponentRegistry').FunctionBindingSpec;
  onDelete: () => void;
  onLabelChange: (id: string, label: string | undefined) => void;
  onPropChange: (id: string, name: string, value?: number | string | boolean) => void;
  onBindingChange: (id: string, phase: BindingPhase, binding: V2FunctionBinding | null) => void;
}

export function CanvasInspector({
  node, component, typeSpec, resolvedNode, functions, files, path, moduleSourceDir, onDelete, onLabelChange, onPropChange, onBindingChange,
}: Props) {
  const specs = propertySpecs(component, typeSpec);
  const description = typeSpec?.description;
  return (
    <>
      <div className="bp-props-head">
        <b>{node.label}</b>
        <span className="bp-note">{node.type}</span>
      </div>
      {description && <p className="bp-note">{description}</p>}
      <label className="bp-field"><span>显示名称</span>
        <input
          key={`label-${component.id}-${component.label ?? ''}`}
          className="bp-input"
          defaultValue={component.label ?? ''}
          placeholder={component.id}
          aria-label="显示名称"
          onBlur={(event) => {
            const next = event.target.value.trim();
            if (next !== (component.label ?? '')) onLabelChange(component.id, next || undefined);
          }}
        />
      </label>
      <p className="bp-note">仅用于 Studio 显示；生成代码仍使用组件 ID。</p>
      <label className="bp-field"><span>组件 ID</span>
        <input className="bp-input id" value={node.id} readOnly aria-label="组件 ID" />
      </label>
      <button className="bp-add" data-id="v2-del-node" onClick={onDelete}>删除节点</button>
      <div className="v2-inspector-meta">
        {node.parent && <span>parent {node.parent}</span>}
        {node.taskId && <span>task {node.taskId}</span>}
        {node.bindingStatus && <span>binding {node.bindingStatus}</span>}
        {node.errorCount > 0 && <span className="is-error">错误 {node.errorCount}</span>}
      </div>

      <PortTable node={node} />

      {specs.length > 0 && (
        <div className="v2-inspector-section">
          <b>属性</b>
          {specs.map((spec) => (
            <PropertyField
              key={spec.name}
              spec={spec}
              value={component.props?.[spec.name]}
              onChange={(value) => onPropChange(component.id, spec.name, value)}
              onReset={() => onPropChange(component.id, spec.name, undefined)}
            />
          ))}
        </div>
      )}

      <BindingEditor
        component={component}
        resolvedNode={resolvedNode}
        functions={functions}
        files={files}
        path={path}
        moduleSourceDir={moduleSourceDir}
        bindingSpec={typeSpec?.functionBinding}
        onChange={onBindingChange}
      />

      <p className="bp-note">布局坐标与视图走 layout.json；属性、连线、绑定走 efw.json。</p>
    </>
  );
}

function propertySpecs(component: V2ModelComponent, typeSpec?: NodeTypeSpec): PropertySpec[] {
  const known = [...(typeSpec?.props ?? getPropertySpecs(component.type))];
  const knownNames = new Set(known.map((item) => item.name));
  for (const [name, value] of Object.entries(component.props ?? {})) {
    if (knownNames.has(name)) continue;
    known.push({ name, kind: inferKind(value), label: name });
  }
  return known;
}

function inferKind(value: unknown): PropertyKind {
  if (typeof value === 'boolean') return 'bool';
  if (typeof value === 'number') return 'number';
  return 'text';
}

function PropertyField({ spec, value, onChange, onReset }: {
  spec: PropertySpec;
  value: string | number | boolean | undefined;
  onChange: (value: string | number | boolean) => void;
  onReset: () => void;
}) {
  const display = value ?? spec.default;
  const hasValue = value !== undefined;
  const hint = [spec.hint, spec.unit].filter(Boolean).join(' · ');
  return (
    <label className="bp-field" title={hint || undefined}>
      <span>{spec.label}{spec.unit ? ` (${spec.unit})` : ''}</span>
      {spec.kind === 'bool' ? (
        <input
          type="checkbox"
          checked={Boolean(display)}
                   aria-label={spec.label}
          onChange={(event) => onChange(event.target.checked)}
        />
      ) : spec.kind === 'select' ? (
        <select
          className="bp-select"
          value={String(display ?? '')}
                   aria-label={spec.label}
          onChange={(event) => onChange(event.target.value)}
        >
          <option value="">未设置</option>
          {(spec.options ?? []).map((option) => <option key={option} value={option}>{option}</option>)}
        </select>
      ) : (
        <input
          key={`${spec.name}-${String(display)}`}
          className={`bp-input${spec.kind === 'number' ? ' num' : ''}`}
          type={spec.kind === 'number' ? 'number' : 'text'}
          defaultValue={String(display ?? '')}
          min={spec.min}
          max={spec.max}
          step={spec.step}
                   aria-label={spec.label}
          placeholder={spec.default === undefined ? undefined : `默认 ${String(spec.default)}`}
          onBlur={(event) => {
            const raw = event.target.value;
            if (spec.kind === 'number') {
              const parsed = Number(raw);
              if (!Number.isFinite(parsed) || parsed === value || (value === undefined && parsed === spec.default)) return;
              onChange(parsed);
              return;
            }
            if (raw !== String(value ?? '') && !(value === undefined && raw === String(spec.default ?? ''))) onChange(raw);
          }}
        />
      )}
      {hasValue && (
        <button
          type="button"
          className="bp-reset"
                   aria-label={`恢复${spec.label}默认值`}
          onClick={onReset}
        >
          重置
        </button>
      )}
    </label>
  );
}

function PortTable({ node }: { node: CanvasNode }) {
  return (
    <div className="v2-inspector-section">
      <b>端口</b>
      {node.inputs.length === 0 && node.outputs.length === 0 && <span className="bp-note">没有解析出的端口。</span>}
      {node.inputs.map((port) => (
        <div key={`in-${port.name}`} className="v2-port-line">
          <span>入</span><code>{port.name}</code><span>{port.channel}/{port.valueType}</span>
        </div>
      ))}
      {node.outputs.map((port) => (
        <div key={`out-${port.name}`} className="v2-port-line">
          <span>出</span><code>{port.name}</code><span>{port.channel}/{port.valueType}</span>
        </div>
      ))}
    </div>
  );
}
