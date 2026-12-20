import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { studioApi } from '../api/studioApi';
import type { ComponentCheckResult } from '../api/componentApi';
import { RpcError } from '../rpc';
import type {
  ComponentBindingContract,
  ComponentCatalog,
  ComponentCatalogEntry,
  ComponentDescriptor,
  ComponentExecution,
  ComponentExecutionEntrypoint,
  ComponentExecutionReturns,
  ComponentExecutionSource,
  ComponentPortDescriptor,
  ComponentPropDescriptor,
  V2ArgumentSource,
} from '../types';

interface Props {
  path: string;
  onChanged: (catalog: ComponentCatalog) => void;
}

const SCALAR_TYPES = ['void', 'bool', 'i8', 'u8', 'i16', 'u16', 'i32', 'u32', 'f32'];
const PROP_KINDS: ComponentPropDescriptor['kind'][] = ['text', 'number', 'bool', 'select'];
const RUN_RETURNS = ['void', 'value', 'status'];
const ID_PATTERN = /^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$/;

function defaultContract(): ComponentBindingContract {
  return {
    run_required: true,
    init_optional: true,
    stop_optional: true,
    context_allowed: true,
    run_returns: ['void', 'status'],
    max_params: 16,
  };
}

function blankAdapter(): ComponentDescriptor {
  return {
    version: 1,
    id: '',
    role: 'adapter',
    label: '',
    category: '工程组件',
    description: '',
    inputs: [],
    outputs: [],
    props: [],
    port_policy: 'fixed',
    binding_contract: defaultContract(),
  };
}

function blankAlgorithm(): ComponentDescriptor {
  return {
    version: 1,
    id: '',
    role: 'algorithm',
    label: '',
    category: '工程组件',
    description: '',
    inputs: [],
    outputs: [],
    props: [],
    port_policy: 'fixed',
    implementation_ref: '',
  };
}

function blankPreset(base = ''): ComponentDescriptor {
  return {
    version: 1,
    id: '',
    role: 'preset',
    label: '',
    category: '工程组件',
    description: '',
    extends: base,
    inputs: [],
    outputs: [],
    props: [],
    port_policy: 'fixed',
  };
}

function descriptorFrom(entry: ComponentCatalogEntry): ComponentDescriptor {
  const descriptor: ComponentDescriptor = {
    version: 1,
    id: entry.id,
    role: entry.role,
    label: entry.label,
    category: entry.category ?? '工程组件',
    description: entry.description ?? '',
    inputs: entry.inputs.map((port) => ({ ...port })),
    outputs: entry.outputs.map((port) => ({ ...port })),
    props: entry.props.map((prop) => ({ ...prop })),
    port_policy: entry.port_policy,
  };
  if (entry.extends) descriptor.extends = entry.extends;
  if (entry.implementation_ref) descriptor.implementation_ref = entry.implementation_ref;
  if (entry.execution) descriptor.execution = {
    ...entry.execution,
    sources: [...entry.execution.sources],
    ...(entry.execution.headers ? { headers: [...entry.execution.headers] } : {}),
    entrypoints: Object.fromEntries(
      Object.entries(entry.execution.entrypoints).map(([phase, value]) => [
        phase,
        typeof value === 'string'
          ? value
          : { ...value, args: value.args.map((arg) => ({ ...arg, source: { ...arg.source } })), returns: { ...value.returns } },
      ]),
    ) as ComponentExecution['entrypoints'],
  };
  if (entry.binding_contract) {
    descriptor.binding_contract = {
      ...entry.binding_contract,
      run_returns: [...entry.binding_contract.run_returns],
    };
  }
  return descriptor;
}

function cleanPort(port: ComponentPortDescriptor): ComponentPortDescriptor {
  const cleaned: ComponentPortDescriptor = {
    name: port.name.trim(),
    channel: port.channel,
    value_type: port.value_type,
  };
  if (port.label?.trim()) cleaned.label = port.label.trim();
  if (port.description?.trim()) cleaned.description = port.description.trim();
  if (port.required) cleaned.required = true;
  return cleaned;
}

function cleanProp(prop: ComponentPropDescriptor): ComponentPropDescriptor {
  const cleaned: ComponentPropDescriptor = {
    name: prop.name.trim(),
    kind: prop.kind,
    label: prop.label.trim() || prop.name.trim(),
  };
  if (prop.default !== undefined && prop.default !== '') cleaned.default = prop.default;
  if (prop.hint?.trim()) cleaned.hint = prop.hint.trim();
  if (typeof prop.min === 'number') cleaned.min = prop.min;
  if (typeof prop.max === 'number') cleaned.max = prop.max;
  if (typeof prop.step === 'number') cleaned.step = prop.step;
  if (prop.unit?.trim()) cleaned.unit = prop.unit.trim();
  if (prop.options?.length) cleaned.options = prop.options.filter(Boolean);
  return cleaned;
}

function cleanDescriptor(draft: ComponentDescriptor): ComponentDescriptor {
  const cleaned: ComponentDescriptor = {
    version: 1,
    id: draft.id.trim(),
    role: draft.role,
    label: draft.label.trim(),
    category: draft.category.trim() || '工程组件',
    inputs: draft.inputs.filter((port) => port.name.trim()).map(cleanPort),
    outputs: draft.outputs.filter((port) => port.name.trim()).map(cleanPort),
    props: draft.props.filter((prop) => prop.name.trim()).map(cleanProp),
    port_policy: draft.port_policy,
  };
  if (draft.description?.trim()) cleaned.description = draft.description.trim();
  if (draft.execution) {
    const entries: [string, ComponentExecution['entrypoints'][keyof ComponentExecution['entrypoints']]][] = [];
    for (const [phase, value] of Object.entries(draft.execution.entrypoints)) {
      if (typeof value === 'string') {
        const functionName = value.trim();
        if (functionName) entries.push([phase, functionName]);
        continue;
      }
      entries.push([phase, {
        ...value,
        function: value.function.trim(),
        args: value.args.map((arg) => ({ ...arg, source: { ...arg.source } })),
        returns: value.returns.kind === 'value'
          ? { kind: 'value', port: value.returns.port }
          : { kind: value.returns.kind },
      }]);
    }
    const entrypoints = Object.fromEntries(entries) as ComponentExecution['entrypoints'];
    cleaned.execution = {
      kind: 'project_c',
      abi: 'efw.binding.v1',
      sources: draft.execution.sources.map((item) => item.trim()).filter(Boolean),
      ...(draft.execution.headers?.length
        ? { headers: draft.execution.headers.map((item) => item.trim()).filter(Boolean) }
        : {}),
      entrypoints,
    };
  }
  if (draft.role === 'preset') {
    if (draft.extends) cleaned.extends = draft.extends;
  } else if (draft.role === 'algorithm') {
    if (draft.implementation_ref?.trim()) cleaned.implementation_ref = draft.implementation_ref.trim();
  } else if (draft.binding_contract) {
    const contract = draft.binding_contract;
    cleaned.binding_contract = {
      run_required: true,
      init_optional: contract.init_optional,
      stop_optional: contract.stop_optional,
      context_allowed: contract.context_allowed,
      run_returns: contract.run_returns.length ? contract.run_returns : ['void'],
      max_params: contract.max_params,
    };
  }
  return cleaned;
}

type EntryPointPhase = 'init' | 'run' | 'stop';
type DescriptorEntrypoint = ComponentExecutionEntrypoint;

const ENTRYPOINT_PHASES: EntryPointPhase[] = ['init', 'run', 'stop'];

function cloneEntrypoint(
  value: ComponentExecution['entrypoints'][keyof ComponentExecution['entrypoints']] | undefined,
): DescriptorEntrypoint {
  if (typeof value === 'string') {
    return {
      function: value,
      args: [],
      returns: { kind: 'void' },
    };
  }
  if (value) {
    return {
      ...value,
      args: value.args.map((arg) => ({ ...arg, source: { ...arg.source } })),
      returns: { ...value.returns },
    };
  }
  return {
    function: '',
    args: [],
    returns: { kind: 'void' },
  };
}

function sourceKey(source: V2ArgumentSource): string {
  if (source.kind === 'context') return 'context';
  if (source.kind === 'prop') return `prop:${source.name ?? ''}`;
  if (source.kind === 'output') return `output:${source.port ?? ''}`;
  return `port:${source.name ?? ''}`;
}

function sourceFromKey(value: string): ComponentExecutionSource {
  if (value === 'context') return { kind: 'context' };
  const [kind, ...rest] = value.split(':');
  const name = rest.join(':');
  if (kind === 'prop') return { kind: 'prop', name };
  if (kind === 'output') return { kind: 'output', port: name };
  return { kind: 'port', name };
}

function dataPorts(ports: ComponentPortDescriptor[]): ComponentPortDescriptor[] {
  return ports.filter((port) => port.channel === 'data');
}

function phaseAllowsData(phase: EntryPointPhase): boolean {
  return phase === 'run';
}

function firstArgumentSource(
  phase: EntryPointPhase,
  contract: ComponentBindingContract | undefined,
  propNames: string[],
  inputPorts: ComponentPortDescriptor[],
  outputPorts: ComponentPortDescriptor[],
): ComponentExecutionSource | null {
  if (contract?.context_allowed) return { kind: 'context' };
  if (propNames[0]) return { kind: 'prop', name: propNames[0] };
  if (phaseAllowsData(phase) && inputPorts[0]) return { kind: 'port', name: inputPorts[0].name };
  if (phaseAllowsData(phase) && outputPorts[0]) return { kind: 'output', port: outputPorts[0].name };
  return null;
}

function phaseLabel(phase: EntryPointPhase): string {
  return phase === 'run' ? 'run' : phase;
}

function validateEntrypoint(
  draft: ComponentDescriptor,
  phase: EntryPointPhase,
  raw: ComponentExecution['entrypoints'][keyof ComponentExecution['entrypoints']] | undefined,
): string | null {
  if (!raw) return phase === 'run' ? '请填写 project_c 的 run 入口函数。' : null;
  const entrypoint = cloneEntrypoint(raw);
  if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(entrypoint.function.trim())) {
    return `${phaseLabel(phase)} 入口函数必须是合法的 C 标识符。`;
  }
  const contract = draft.binding_contract;
  if (phase === 'init' && contract && !contract.init_optional) return '当前组件契约不允许 init 入口。';
  if (phase === 'stop' && contract && !contract.stop_optional) return '当前组件契约不允许 stop 入口。';
  const inputs = dataPorts(draft.inputs);
  const outputs = dataPorts(draft.outputs);
  const props = new Set(draft.props.map((prop) => prop.name.trim()).filter(Boolean));
  const seen = new Set<number>();
  for (const arg of entrypoint.args) {
    if (arg.param !== seen.size || seen.has(arg.param)) return `${phaseLabel(phase)} 参数映射必须从 0 开始连续编号。`;
    seen.add(arg.param);
    const source = arg.source;
    if (source.kind === 'context') {
      if (!contract?.context_allowed) return `${phaseLabel(phase)} 不允许使用 context。`;
      continue;
    }
    if (source.kind === 'prop') {
      if (!props.has(source.name ?? '')) return `${phaseLabel(phase)} 引用了不存在的属性。`;
      continue;
    }
    if (!phaseAllowsData(phase)) return `${phaseLabel(phase)} 只能使用 context 或 prop 参数。`;
    if (source.kind === 'port' && !inputs.some((port) => port.name === source.name)) {
      return `${phaseLabel(phase)} 引用了不存在的 data 输入端口。`;
    }
    if (source.kind === 'output' && !outputs.some((port) => port.name === source.port)) {
      return `${phaseLabel(phase)} 引用了不存在的 data 输出端口。`;
    }
  }
  const returns = entrypoint.returns;
  if (phase !== 'run' && returns.kind === 'value') return `${phaseLabel(phase)} 不能返回 data value。`;
  if (returns.kind === 'value' && !outputs.some((port) => port.name === returns.port)) {
    return `${phaseLabel(phase)} 的返回端口不存在或不是 data 输出。`;
  }
  return null;
}

function validate(draft: ComponentDescriptor): string | null {
  if (!ID_PATTERN.test(draft.id.trim())) {
    return '组件 ID 只能使用小写字母、数字、下划线和点，例如 vendor.my_sensor。';
  }
  if (!draft.label.trim()) return '请填写显示名称。';
  if (draft.role === 'preset' && !draft.extends) return '工程预设必须选择一个基类。';
  if (draft.role === 'algorithm' && !draft.implementation_ref?.trim()) return '工程算法组件必须选择一个受信任的 EFW 实现。';
  if (draft.role === 'algorithm' && draft.port_policy !== 'fixed') return '运行时算法组件必须使用固定端口。';
  if (draft.execution && draft.role !== 'adapter') return 'project_c 实现目前只能挂在 adapter 上。';
  if (draft.execution && draft.execution.sources.length === 0) return '请至少填写一个 project_c 源文件。';
  if (draft.execution) {
    for (const phase of ENTRYPOINT_PHASES) {
      const problem = validateEntrypoint(draft, phase, draft.execution.entrypoints[phase]);
      if (problem) return problem;
    }
  }
  if (draft.inputs.length > 16 || draft.outputs.length > 16) return '输入/输出端口各自最多 16 个。';
  for (const ports of [draft.inputs, draft.outputs]) {
    const names = ports.map((port) => port.name.trim()).filter(Boolean);
    if (new Set(names).size !== names.length) return '同一方向的端口名不能重复。';
  }
  if (draft.props.length > 32) return '属性最多 32 个。';
  return null;
}

export function ComponentWorkshop({ path, onChanged }: Props) {
  const [catalog, setCatalog] = useState<ComponentCatalog | null>(null);
  const [draft, setDraft] = useState<ComponentDescriptor | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedRevision, setSelectedRevision] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);
  const [checkBusy, setCheckBusy] = useState(false);
  const [checkResult, setCheckResult] = useState<ComponentCheckResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const requestRef = useRef(0);

  const load = useCallback(async () => {
    const token = ++requestRef.current;
    setError(null);
    try {
      const next = await studioApi.component.list(path);
      if (token !== requestRef.current) return;
      setCatalog(next);
      onChanged(next);
    } catch (failure) {
      if (token !== requestRef.current) return;
      setError(failure instanceof RpcError ? failure.message : '无法读取组件注册表');
    }
  }, [onChanged, path]);

  useEffect(() => {
    setCatalog(null);
    setDraft(null);
    setSelectedId(null);
    setSelectedRevision(undefined);
    void load();
    return () => { requestRef.current += 1; };
  }, [load]);

  const project = useMemo(
    () => (catalog?.components ?? []).filter((entry) => !entry.builtin)
      .sort((left, right) => left.label.localeCompare(right.label)),
    [catalog],
  );
  const builtin = useMemo(
    () => (catalog?.components ?? []).filter((entry) => entry.builtin)
      .sort((left, right) => left.label.localeCompare(right.label)),
    [catalog],
  );
  const bases = useMemo(
    () => (catalog?.components ?? []).filter((entry) => entry.role === 'adapter' || entry.role === 'preset'),
    [catalog],
  );
  const implementations = useMemo(
    () => (catalog?.components ?? []).filter((entry) => entry.builtin && entry.role === 'algorithm' && entry.implementation),
    [catalog],
  );

  const select = (id: string) => {
    const entry = project.find((item) => item.id === id);
    if (!entry) return;
    setSelectedId(id);
    setSelectedRevision(entry.revision);
    setDraft(descriptorFrom(entry));
    setError(null);
    setNotice(null);
    setCheckResult(null);
    setConfirmDelete(false);
  };

  const startAdapter = () => {
    setSelectedId(null);
    setSelectedRevision(undefined);
    setDraft(blankAdapter());
    setError(null);
    setNotice(null);
    setCheckResult(null);
    setConfirmDelete(false);
  };

  const startPreset = () => {
    setSelectedId(null);
    setSelectedRevision(undefined);
    setDraft(blankPreset(bases[0]?.id ?? ''));
    setError(null);
    setNotice(null);
    setCheckResult(null);
    setConfirmDelete(false);
  };

  const startAlgorithm = () => {
    setSelectedId(null);
    setSelectedRevision(undefined);
    setDraft({ ...blankAlgorithm(), implementation_ref: implementations[0]?.implementation ?? '' });
    setError(null);
    setNotice(null);
    setCheckResult(null);
    setConfirmDelete(false);
  };

  const update = (patch: Partial<ComponentDescriptor>) => {
    setDraft((current) => (current ? { ...current, ...patch } : current));
    setCheckResult(null);
    setNotice(null);
  };

  const toggleProjectC = (enabled: boolean) => {
    update(enabled ? {
      execution: draft?.execution ?? {
        kind: 'project_c',
        abi: 'efw.binding.v1',
        sources: ['src/components/component.c'],
        headers: [],
        entrypoints: { run: 'component_run' },
      },
    } : { execution: undefined });
  };

  const updateExecution = (patch: Partial<ComponentExecution>) => {
    if (!draft?.execution) return;
    update({ execution: { ...draft.execution, ...patch } });
  };

  const checkComponent = async () => {
    if (!draft || busy || checkBusy) return;
    const problem = validate(draft);
    if (problem) {
      setError(problem);
      setCheckResult(null);
      return;
    }
    setCheckBusy(true);
    setError(null);
    try {
      const result = await studioApi.component.check(path, cleanDescriptor(draft));
      setCheckResult(result);
    } catch (failure) {
      setError(failure instanceof RpcError ? failure.message : '组件检查失败');
    } finally {
      setCheckBusy(false);
    }
  };

  const save = async () => {
    if (!draft || busy) return;
    const problem = validate(draft);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const next = await studioApi.component.save(path, cleanDescriptor(draft), selectedRevision);
      setCatalog(next);
      onChanged(next);
      setSelectedId(draft.id.trim());
      setSelectedRevision(next.components.find((item) => item.id === draft.id.trim())?.revision);
      setNotice('已保存到 .efw/components。进入蓝图侧栏即可使用。');
      setConfirmDelete(false);
    } catch (failure) {
      setError(failure instanceof RpcError ? failure.message : '保存失败');
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!selectedId || busy) return;
    setBusy(true);
    setError(null);
    try {
      const next = await studioApi.component.delete(path, selectedId, selectedRevision);
      setCatalog(next);
      onChanged(next);
      setDraft(null);
      setSelectedId(null);
      setSelectedRevision(undefined);
      setConfirmDelete(false);
      setNotice('组件已删除。');
    } catch (failure) {
      setError(failure instanceof RpcError ? failure.message : '删除失败');
    } finally {
      setBusy(false);
    }
  };

  const inherited = draft?.role === 'preset'
    ? bases.find((entry) => entry.id === draft.extends)
    : undefined;

  return (
    <div className="component-workshop" data-id="component-workshop">
      <div className="section-header">组件工坊</div>
      <p className="blueprint-sidebar-hint">
        工程组件可以声明可复用的端口、属性和绑定契约，也可以引用已接入 EFW 的运行时实现。工作台不注入任意代码；保存后可在蓝图中使用。
      </p>
      {error && <p className="v2-message is-error" data-id="component-error" role="alert">{error}</p>}
      {notice && <p className="v2-message" data-id="component-notice" role="status">{notice}</p>}
      {!catalog && !error && <p className="v2-hint">正在读取组件注册表…</p>}
      {(catalog?.diagnostics ?? []).map((item) => (
        <p key={`${item.code}-${item.message}`} className="v2-message is-error" role="alert">
          {item.code ? `${item.code}: ` : ''}{item.message}
        </p>
      ))}

      <div className="component-actions">
        <button className="bp-add" data-id="component-new-adapter" onClick={startAdapter}>新建适配器</button>
        <button className="bp-add" data-id="component-new-preset" onClick={startPreset}>新建预设</button>
        <button className="bp-add" data-id="component-new-algorithm" disabled={!implementations.length} onClick={startAlgorithm}>新建运行时组件</button>
      </div>

      <section className="blueprint-tool-section" aria-label="工程组件">
        <h3>工程组件 <small>{project.length}</small></h3>
        {project.length === 0 && <p className="v2-hint">还没有工程组件。适配器声明一个 C 函数契约；预设收窄已有适配器的端口。</p>}
        {project.map((entry) => (
          <button key={entry.id} className={`component-row${selectedId === entry.id ? ' is-active' : ''}`}
            data-id={`component-pick-${entry.id}`} onClick={() => select(entry.id)}>
            <span>{entry.label || entry.id}</span>
            <small>{entry.role === 'preset' ? `预设 · ${entry.extends ?? ''}` : entry.role === 'algorithm' ? `运行时组件 · ${entry.implementation_ref ?? entry.implementation ?? ''}` : '适配器'}</small>
          </button>
        ))}
      </section>

      {draft && (
        <section className="blueprint-tool-section component-form" aria-label="组件编辑器" data-id="component-editor">
          <h3>{selectedId ? `编辑 ${selectedId}` : draft.role === 'adapter' ? '新建适配器' : draft.role === 'preset' ? '新建预设' : '新建运行时组件'}</h3>
          <label className="bp-field"><span>组件 ID</span>
            <input className="bp-input" value={draft.id} readOnly={!!selectedId} spellCheck={false}
              placeholder="vendor.my_sensor" aria-label="组件 ID" data-id="component-id"
              onChange={(event) => update({ id: event.target.value })} />
          </label>
          <label className="bp-field"><span>显示名称</span>
            <input className="bp-input" value={draft.label} placeholder="我的传感器" data-id="component-label"
              aria-label="显示名称" onChange={(event) => update({ label: event.target.value })} />
          </label>
          <label className="bp-field"><span>分类</span>
            <input className="bp-input" value={draft.category} placeholder="工程组件" data-id="component-category"
              aria-label="分类" onChange={(event) => update({ category: event.target.value })} />
          </label>
          <label className="bp-field"><span>说明</span>
            <input className="bp-input" value={draft.description ?? ''} placeholder="这个组件做什么" data-id="component-description"
              aria-label="说明" onChange={(event) => update({ description: event.target.value })} />
          </label>

          {draft.role === 'preset' ? (
            <>
              <label className="bp-field"><span>基类</span>
                <select className="bp-select" value={draft.extends ?? ''} aria-label="基类"
                  onChange={(event) => update({ extends: event.target.value })}>
                  <option value="">选择适配器或预设</option>
                  {bases.map((base) => (
                    <option key={base.id} value={base.id}>{base.label} · {base.id}</option>
                  ))}
                </select>
              </label>
              {inherited && (
                <div className="component-inherited">
                  <p className="bp-note">继承端口（预设只能在基类端口内收窄）：</p>
                  {[...inherited.inputs.map((port) => `入 ${port.name} · ${port.channel}/${port.value_type}`),
                    ...inherited.outputs.map((port) => `出 ${port.name} · ${port.channel}/${port.value_type}`)]
                    .map((line) => <code key={line}>{line}</code>)}
                  {inherited.inputs.length + inherited.outputs.length === 0 && <span className="v2-hint">基类没有声明端口。</span>}
                </div>
              )}
            </>
          ) : (
            <>
              {draft.role === 'adapter' && (
                <>
                  <div className="bp-field"><span>实现方式</span>
                    <label><input type="checkbox" checked={!!draft.execution}
                      onChange={(event) => toggleProjectC(event.target.checked)} /> 使用项目 C 实现（project_c）</label>
                  </div>
                  {draft.execution && (
                    <>
                      <label className="bp-field"><span>C 源文件</span>
                        <input className="bp-input" value={draft.execution.sources.join(', ')}
                          placeholder="src/components/my_component.c" aria-label="C 源文件"
                          onChange={(event) => updateExecution({ sources: event.target.value.split(',').map((item) => item.trim()).filter(Boolean) })} />
                      </label>
                      <label className="bp-field"><span>头文件（可选）</span>
                        <input className="bp-input" value={(draft.execution.headers ?? []).join(', ')}
                          placeholder="src/components/my_component.h" aria-label="头文件"
                          onChange={(event) => updateExecution({ headers: event.target.value.split(',').map((item) => item.trim()).filter(Boolean) })} />
                      </label>
                      <EntrypointEditor
                        entrypoints={draft.execution.entrypoints}
                        inputs={draft.inputs}
                        outputs={draft.outputs}
                        props={draft.props}
                        contract={draft.binding_contract}
                        onChange={(entrypoints) => updateExecution({ entrypoints })}
                      />
                    </>
                  )}
                </>
              )}
              {draft.role === 'adapter' && (
                <label className="bp-field"><span>端口模式</span>
                  <select className="bp-select" value={draft.port_policy} aria-label="端口模式"
                    onChange={(event) => update({ port_policy: event.target.value as ComponentDescriptor['port_policy'] })}>
                    <option value="fixed">固定端口</option>
                    <option value="instance_data">实例数据端口（通用组件）</option>
                  </select>
                </label>
              )}
              {draft.role === 'algorithm' && (
                <label className="bp-field"><span>受信任的 EFW 实现</span>
                  <select className="bp-select" value={draft.implementation_ref ?? ''} aria-label="受信任的 EFW 实现"
                    onChange={(event) => update({ implementation_ref: event.target.value })}>
                    <option value="">选择运行时实现</option>
                    {implementations.map((item) => (
                      <option key={item.id} value={item.implementation ?? ''}>{item.label} · {item.implementation}</option>
                    ))}
                  </select>
                </label>
              )}
              <PortEditor title="输入端口" ports={draft.inputs}
                onChange={(inputs) => update({ inputs })} />
              <PortEditor title="输出端口" ports={draft.outputs}
                onChange={(outputs) => update({ outputs })} />
              <PropEditor props={draft.props} onChange={(props) => update({ props })} />
              {draft.role === 'adapter' && (
                <ContractEditor
                  contract={draft.binding_contract ?? defaultContract()}
                  onChange={(binding_contract) => update({ binding_contract })} />
              )}
            </>
          )}

          <div className="component-form-actions">
            <button className="btn" disabled={busy || checkBusy} data-id="component-check" onClick={() => void checkComponent()}>
              {checkBusy ? '检查中…' : '检查组件'}
            </button>
            <button className="btn primary" disabled={busy || checkBusy} data-id="component-save" onClick={() => void save()}>
              {busy ? '保存中…' : '保存组件'}
            </button>
            {selectedId && (confirmDelete ? (
              <>
                <button className="btn danger" disabled={busy} data-id="component-delete-confirm" onClick={() => void remove()}>确认删除</button>
                <button className="btn" disabled={busy} onClick={() => setConfirmDelete(false)}>取消</button>
              </>
            ) : (
              <button className="btn" disabled={busy} data-id="component-delete" onClick={() => setConfirmDelete(true)}>删除</button>
            ))}
          </div>
          {checkResult && (
            <div className={`component-check-result${checkResult.ok ? '' : ' is-error'}`} data-id="component-check-result" role="status">
              <b>{checkResult.ok ? '组件检查通过' : '组件检查未通过'}</b>
              <span> · {checkResult.status}</span>
              {checkResult.diagnostics.map((item) => (
                <p key={item.id || `${item.code}-${item.message}`} className={item.level === 'error' ? 'v2-message is-error' : 'v2-message'}>
                  {item.code ? `${item.code}: ` : ''}{item.message}
                </p>
              ))}
            </div>
          )}
          <p className="bp-note">检查不会写入组件文件；保存会立即校验注册表。如果其他工程组件继承它，删除会被拒绝。</p>
        </section>
      )}

      <details className="blueprint-tool-section">
        <summary>内置组件 <small>{builtin.length}</small></summary>
        {builtin.map((entry) => (
          <div key={entry.id} className="component-row is-readonly">
            <span>{entry.label}</span>
            <small>{entry.role} · {entry.id}</small>
          </div>
        ))}
      </details>
    </div>
  );
}

function EntrypointEditor({ entrypoints, inputs, outputs, props, contract, onChange }: {
  entrypoints: ComponentExecution['entrypoints'];
  inputs: ComponentPortDescriptor[];
  outputs: ComponentPortDescriptor[];
  props: ComponentPropDescriptor[];
  contract?: ComponentBindingContract;
  onChange: (entrypoints: ComponentExecution['entrypoints']) => void;
}) {
  const inputPorts = dataPorts(inputs);
  const outputPorts = dataPorts(outputs);
  const propNames = props.map((prop) => prop.name.trim()).filter(Boolean);

  const update = (phase: EntryPointPhase, patch: (current: DescriptorEntrypoint) => DescriptorEntrypoint) => {
    const current = cloneEntrypoint(entrypoints[phase]);
    const next = { ...entrypoints, [phase]: patch(current) };
    onChange(next as ComponentExecution['entrypoints']);
  };

  const removeOptional = (phase: 'init' | 'stop') => {
    const next = { ...entrypoints } as Partial<ComponentExecution['entrypoints']>;
    delete next[phase];
    onChange(next as ComponentExecution['entrypoints']);
  };

  const updateArg = (phase: EntryPointPhase, index: number, raw: string) => {
    update(phase, (current) => {
      const args = current.args.filter((_, argIndex) => argIndex !== index);
      if (raw) args.splice(index, 0, { param: index, source: sourceFromKey(raw) });
      return {
        ...current,
        args: args.map((arg, argIndex) => ({ ...arg, param: argIndex })),
      };
    });
  };

  const addArg = (phase: EntryPointPhase) => {
    const source = firstArgumentSource(phase, contract, propNames, inputPorts, outputPorts);
    if (!source) return;
    update(phase, (current) => ({
      ...current,
      args: [...current.args, { param: current.args.length, source }],
    }));
  };

  const updateReturns = (phase: EntryPointPhase, kind: ComponentExecutionReturns['kind']) => {
    update(phase, (current) => ({
      ...current,
      returns: kind === 'value'
        ? { kind: 'value', port: current.returns.kind === 'value'
            ? current.returns.port
            : outputPorts[0]?.name ?? '' }
        : { kind },
    }));
  };

  return (
    <div className="component-subsection" data-id="component-entrypoints">
      <div className="component-subhead"><b>执行入口</b></div>
      <p className="bp-note">入口函数可以使用当前组件声明的端口、属性和上下文。高级编辑会保留结构化参数映射。</p>
      {ENTRYPOINT_PHASES.map((phase) => {
        const raw = entrypoints[phase];
        const entrypoint = raw ? cloneEntrypoint(raw) : null;
        const optional = phase !== 'run';
        const allowedReturns = phase === 'run' ? ['void', 'status', 'value'] : ['void', 'status'];
        const canContext = !!contract?.context_allowed;
        const canData = phaseAllowsData(phase);
        const maxParams = contract?.max_params ?? 16;
        const canAddArgument = !!firstArgumentSource(phase, contract, propNames, inputPorts, outputPorts);
        return (
          <div className="component-entrypoint" key={phase} data-id={`component-entrypoint-${phase}`}>
            <div className="component-subhead"><b>{phase} 入口{optional ? '（可选）' : ''}</b></div>
            {optional && !entrypoint ? (
              <button className="bp-add" data-id={`component-enable-entrypoint-${phase}`}
                onClick={() => update(phase, (current) => current)}>启用 {phase}</button>
            ) : entrypoint && (
              <>
                <label className="bp-field"><span>函数名</span>
                  <input className="bp-input" value={entrypoint.function} placeholder={`component_${phase}`}
                    aria-label={`${phase} 入口函数`} data-id={`component-entrypoint-function-${phase}`}
                    onChange={(event) => update(phase, (current) => ({ ...current, function: event.target.value }))} />
                </label>
                <label className="bp-field"><span>返回方式</span>
                  <select className="bp-select" value={entrypoint.returns.kind} aria-label={`${phase} 返回方式`}
                    onChange={(
                      event,
                    ) => updateReturns(phase, event.target.value as ComponentExecutionReturns['kind'])}>
                    {allowedReturns.map((kind) => <option key={kind} value={kind}>{kind === 'value' ? 'value（数据输出）' : kind}</option>)}
                  </select>
                </label>
                {entrypoint.returns.kind === 'value' && (
                  <label className="bp-field"><span>返回端口</span>
                    <select className="bp-select" value={entrypoint.returns.port ?? ''} aria-label={`${phase} 返回端口`}
                      onChange={(event) => update(phase, (current) => ({
                        ...current,
                        returns: { kind: 'value', port: event.target.value },
                      }))}>
                      <option value="">选择 data 输出</option>
                      {outputPorts.map((port) => <option key={port.name} value={port.name}>{port.name}</option>)}
                    </select>
                  </label>
                )}
                <div className="component-subhead"><b>参数映射</b>
                  <button className="bp-add" disabled={entrypoint.args.length >= maxParams || !canAddArgument}
                    aria-label={`添加${phase}参数`} data-id={`component-add-arg-${phase}`}
                    onClick={() => addArg(phase)}>添加</button>
                </div>
                {entrypoint.args.length === 0 && <p className="v2-hint">没有参数映射。</p>}
                {entrypoint.args.map((arg, index) => (
                  <div className="component-port-main" key={`${phase}-${arg.param}`}>
                    <span className="bp-note">参数 {index}</span>
                    <select className="bp-select" value={sourceKey(arg.source)} aria-label={`${phase} 参数 ${index} 来源`}
                      onChange={(event) => updateArg(phase, index, event.target.value)}>
                      <option value="">未映射</option>
                      {canContext && <option value="context">上下文</option>}
                      {propNames.map((name) => <option key={`prop-${name}`} value={`prop:${name}`}>属性 · {name}</option>)}
                      {canData && inputPorts.map((port) => <option key={`input-${port.name}`} value={`port:${port.name}`}>输入 · {port.name}</option>)}
                      {canData && outputPorts.map((port) => <option key={`output-${port.name}`} value={`output:${port.name}`}>输出 · {port.name}</option>)}
                    </select>
                  </div>
                ))}
                {optional && <button className="bp-reset" onClick={() => removeOptional(phase)}>移除 {phase} 入口</button>}
              </>
            )}
          </div>
        );
      })}
    </div>
  );
}

function PortEditor({ title, ports, onChange }: {
  title: string;
  ports: ComponentPortDescriptor[];
  onChange: (ports: ComponentPortDescriptor[]) => void;
}) {
  const patch = (index: number, value: Partial<ComponentPortDescriptor>) => {
    onChange(ports.map((port, current) => (current === index ? { ...port, ...value } : port)));
  };
  return (
    <div className="component-subsection">
      <div className="component-subhead">
        <b>{title}</b>
        <button className="bp-add" aria-label={`添加${title}`} data-id={`component-add-${title}`}
          onClick={() => onChange([...ports, { name: '', channel: 'data', value_type: 'f32' }])}>添加</button>
      </div>
      {ports.length === 0 && <p className="v2-hint">没有端口。</p>}
      {ports.map((port, index) => (
        <div className="component-port" key={index}>
          <div className="component-port-main">
            <input className="bp-input" value={port.name} placeholder="名称" aria-label={`${title}名称`}
              data-id={`${title}-name-${index}`} onChange={(event) => patch(index, { name: event.target.value })} />
            <select className="bp-select" value={port.channel} aria-label={`${title}通道`}
              onChange={(event) => patch(index, { channel: event.target.value as ComponentPortDescriptor['channel'] })}>
              <option value="event">事件</option>
              <option value="data">数据</option>
            </select>
            <select className="bp-select" value={port.value_type} aria-label={`${title}类型`}
              onChange={(event) => patch(index, { value_type: event.target.value })}>
              {SCALAR_TYPES.map((type) => <option key={type} value={type}>{type}</option>)}
            </select>
            <button className="bp-reset" aria-label={`删除${title} ${port.name}`}
              onClick={() => onChange(ports.filter((_, current) => current !== index))}>×</button>
          </div>
          <div className="component-port-extra">
            <label><input type="checkbox" checked={!!port.required}
              onChange={(event) => patch(index, { required: event.target.checked })} /> 必填</label>
            <input className="bp-input" value={port.label ?? ''} placeholder="端口显示名"
              aria-label={`${title}显示名`} onChange={(event) => patch(index, { label: event.target.value })} />
            <input className="bp-input" value={port.description ?? ''} placeholder="端口说明"
              aria-label={`${title}说明`} onChange={(event) => patch(index, { description: event.target.value })} />
          </div>
        </div>
      ))}
    </div>
  );
}

function PropEditor({ props, onChange }: {
  props: ComponentPropDescriptor[];
  onChange: (props: ComponentPropDescriptor[]) => void;
}) {
  const patch = (index: number, value: Partial<ComponentPropDescriptor>) => {
    onChange(props.map((prop, current) => (current === index ? { ...prop, ...value } : prop)));
  };
  return (
    <div className="component-subsection">
      <div className="component-subhead">
        <b>属性</b>
        <button className="bp-add" aria-label="添加属性" data-id="component-add-property"
          onClick={() => onChange([...props, { name: '', kind: 'number', label: '' }])}>添加</button>
      </div>
      {props.length === 0 && <p className="v2-hint">没有属性。</p>}
      {props.map((prop, index) => (
        <div className="component-prop" key={index}>
          <div className="component-port-main">
            <input className="bp-input" value={prop.name} placeholder="名称" aria-label="属性名称"
              onChange={(event) => patch(index, { name: event.target.value })} />
            <select className="bp-select" value={prop.kind} aria-label="属性类型"
              onChange={(event) => patch(index, { kind: event.target.value as ComponentPropDescriptor['kind'] })}>
              {PROP_KINDS.map((kind) => <option key={kind} value={kind}>{kind}</option>)}
            </select>
            <button className="bp-reset" aria-label={`删除属性 ${prop.name}`}
              onClick={() => onChange(props.filter((_, current) => current !== index))}>×</button>
          </div>
          <div className="component-port-extra">
            <input className="bp-input" value={prop.label} placeholder="显示名" aria-label="属性显示名"
              onChange={(event) => patch(index, { label: event.target.value })} />
            <input className="bp-input" value={prop.unit ?? ''} placeholder="单位" aria-label="属性单位"
              onChange={(event) => patch(index, { unit: event.target.value })} />
          </div>
          {prop.kind === 'select' && (
            <input className="bp-input" value={(prop.options ?? []).join(', ')} placeholder="选项，用逗号分隔"
              aria-label="属性选项"
              onChange={(event) => patch(index, {
                options: event.target.value.split(',').map((item) => item.trim()).filter(Boolean),
              })} />
          )}
          <input className="bp-input" value={prop.hint ?? ''} placeholder="提示" aria-label="属性提示"
            onChange={(event) => patch(index, { hint: event.target.value })} />
        </div>
      ))}
    </div>
  );
}

function ContractEditor({ contract, onChange }: {
  contract: ComponentBindingContract;
  onChange: (contract: ComponentBindingContract) => void;
}) {
  const toggleReturn = (value: string) => {
    const exists = contract.run_returns.includes(value);
    const next = exists
      ? contract.run_returns.filter((item) => item !== value)
      : [...contract.run_returns, value];
    onChange({ ...contract, run_returns: next.length ? next : ['void'] });
  };
  return (
    <div className="component-subsection">
      <div className="component-subhead"><b>绑定契约</b></div>
      <p className="bp-note">run 必须绑定；init/stop 可选。算法和内置节点不绑定用户函数。</p>
      <label className="component-check"><input type="checkbox" checked
        readOnly disabled /> run 必填</label>
      <label className="component-check"><input type="checkbox" checked={!!contract.init_optional}
        onChange={(event) => onChange({ ...contract, init_optional: event.target.checked })} /> 允许 init</label>
      <label className="component-check"><input type="checkbox" checked={!!contract.stop_optional}
        onChange={(event) => onChange({ ...contract, stop_optional: event.target.checked })} /> 允许 stop</label>
      <label className="component-check"><input type="checkbox" checked={!!contract.context_allowed}
        onChange={(event) => onChange({ ...contract, context_allowed: event.target.checked })} /> 允许 context</label>
      <div className="component-returns">
        <span>run 返回值</span>
        {RUN_RETURNS.map((value) => (
          <label key={value} className="component-check">
            <input type="checkbox" checked={contract.run_returns.includes(value)}
              onChange={() => toggleReturn(value)} /> {value}
          </label>
        ))}
      </div>
      <label className="bp-field"><span>最大参数数</span>
        <input className="bp-input num" type="number" min={0} max={32}
          value={contract.max_params ?? 16} aria-label="最大参数数"
          onChange={(event) => {
            const parsed = Number(event.target.value);
            onChange({ ...contract, max_params: Number.isFinite(parsed) ? parsed : 0 });
          }} />
      </label>
    </div>
  );
}
