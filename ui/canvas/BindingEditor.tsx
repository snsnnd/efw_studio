import { useMemo, useState } from 'react';
import { studioApi } from '../api/studioApi';
import { RpcError } from '../rpc';
import type { FunctionBindingSpec } from '../registry/ComponentRegistry';
import type { FunctionSymbol, V2ArgumentSource, V2BindingArg, V2FnReturns, V2FunctionBinding, V2ResolvedNode, V2ResolvedPort, V2ModelComponent } from '../types';

export const BINDING_PHASES = ['init', 'run', 'stop'] as const;
export type BindingPhase = typeof BINDING_PHASES[number];

const PHASE_LABEL: Record<BindingPhase, string> = {
  init: 'init 函数（启动一次）',
  run: 'run 函数（每周期）',
  stop: 'stop 函数（停机一次）',
};

interface Props {
  component: V2ModelComponent;
  resolvedNode: V2ResolvedNode | undefined;
  functions: FunctionSymbol[];
  files: string[];
  path: string;
  moduleSourceDir: string;
  bindingSpec?: FunctionBindingSpec;
  onChange: (id: string, phase: BindingPhase, binding: V2FunctionBinding | null) => void;
}

type ReturnMode = 'void' | 'status' | 'value';

interface CreatorState {
  phase: BindingPhase;
  name: string;
  file: string;
  newFile: string;
  returns: ReturnMode;
  returnPort: string;
}

const C_TYPES: Record<string, string> = {
  bool: 'uint8_t',
  i8: 'int8_t',
  u8: 'uint8_t',
  i16: 'int16_t',
  u16: 'uint16_t',
  i32: 'int32_t',
  u32: 'uint32_t',
  f32: 'float',
};

function cType(valueType: string): string | null {
  return C_TYPES[valueType] ?? null;
}

function pascalId(id: string): string {
  const parts = id.split(/[^A-Za-z0-9]+/).filter(Boolean);
  const name = parts.map((part) => part[0].toUpperCase() + part.slice(1)).join('');
  return name || 'Component';
}

function stubName(component: V2ModelComponent, phase: BindingPhase): string {
  return `${pascalId(component.id)}_Efw${phase[0].toUpperCase()}${phase.slice(1)}`;
}

function dataPorts(ports: V2ResolvedPort[] | undefined): V2ResolvedPort[] {
  return (ports ?? []).filter((port) => port.channel === 'data');
}

export function BindingEditor({
  component, resolvedNode, functions, files, path, moduleSourceDir, bindingSpec, onChange,
}: Props) {
  const [fileFilter, setFileFilter] = useState('');
  const [creator, setCreator] = useState<CreatorState | null>(null);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState('');
  const [created, setCreated] = useState('');
  const moduleFiles = useMemo(() => files
    .filter((file) => file.endsWith('.c'))
    .filter((file) => !moduleSourceDir || file === moduleSourceDir || file.startsWith(`${moduleSourceDir}/`))
    .sort(), [files, moduleSourceDir]);

  const role = resolvedNode?.role;
  const canBind = !!bindingSpec || role === 'adapter' || role === 'preset' || !!component.bindings;
  if (!canBind) return null;

  const available = functions
    .filter((item) => item.kind === 'def')
    .filter((item) => !moduleSourceDir || item.scope === moduleSourceDir || item.scope.startsWith(`${moduleSourceDir}/`))
    .filter((item) => !fileFilter || item.file === fileFilter)
    .sort((a, b) => a.name.localeCompare(b.name));
  const inputs = dataPorts(resolvedNode?.inputs);
  const outputs = dataPorts(resolvedNode?.outputs);
  const props = Object.keys(component.props ?? {});
  const context = component.context;
  const contextBase = context?.c_type.replace(/^struct\s+/, '').replace(/\s*\*.*$/, '').trim() ?? '';

  const defaultReturns = (phase: BindingPhase): ReturnMode => {
    if (phase !== 'run') return bindingSpec?.return === 'status' ? 'status' : 'void';
    if (bindingSpec?.return === 'status') return 'status';
    if (bindingSpec?.return === 'data_output' && outputs.length > 0) return 'value';
    return outputs.length > 0 ? 'value' : 'void';
  };

  const openCreator = (phase: BindingPhase) => {
    const preferred = fileFilter && moduleFiles.includes(fileFilter) ? fileFilter : moduleFiles[0];
    const directory = moduleSourceDir || 'src';
    setCreator({
      phase,
      name: stubName(component, phase),
      file: preferred ?? '__new__',
      newFile: `${directory}/${component.id.replace(/[^A-Za-z0-9_]+/g, '_')}.c`,
      returns: defaultReturns(phase),
      returnPort: outputs[0]?.name ?? '',
    });
    setCreateError('');
    setCreated('');
  };

  const bind = (phase: BindingPhase, name: string) => {
    if (!name) {
      onChange(component.id, phase, null);
      return;
    }
    const binding = component.bindings?.[phase];
    if (binding?.function === name) return;
    const fn = available.find((item) => item.name === name);
    const args: V2BindingArg[] = [];
    let cursor = 0;
    for (const [index, param] of (fn?.params ?? []).entries()) {
      const isContext = param.context || (!!contextBase && param.type.includes(contextBase));
      if (isContext) {
        args.push({ param: index, source: { kind: 'context' } });
        continue;
      }
      const port = inputs[cursor];
      if (port) {
        args.push({ param: index, source: { kind: 'port', name: port.name } });
        cursor += 1;
      }
    }
    onChange(component.id, phase, { function: name, args, returns: inferReturns(fn, outputs, bindingSpec) });
  };

  const createFunction = async () => {
    if (!creator || creating) return;
    setCreateError('');
    const name = creator.name.trim();
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) {
      setCreateError('函数名必须是合法的 C 标识符。');
      return;
    }
    const file = (creator.file === '__new__' ? creator.newFile : creator.file).trim().replace(/\\/g, '/');
    if (!file.endsWith('.c')) {
      setCreateError('目标文件必须是 .c 文件。');
      return;
    }
    if (moduleSourceDir && file !== moduleSourceDir && !file.startsWith(`${moduleSourceDir}/`)) {
      setCreateError(`只能把函数写进当前模块目录 ${moduleSourceDir}/。`);
      return;
    }
    const params: { name: string; type: string; source: 'context' | 'port'; port?: string }[] = [];
    if (contextBase) params.push({ name: 'context', type: `${contextBase} *`, source: 'context' });
    const used = new Set(params.map((item) => item.name));
    for (const port of inputs) {
      const type = cType(port.value_type);
      if (!type) {
        setCreateError(`端口 ${port.name} 的类型 ${port.value_type} 暂不支持自动生成，请手写函数。`);
        return;
      }
      let paramName = port.name;
      while (used.has(paramName)) paramName = `${paramName}_port`;
      used.add(paramName);
      params.push({ name: paramName, type, source: 'port', port: port.name });
    }
    let returnType = 'void';
    let returns: V2FnReturns = { kind: 'void' };
    if (creator.returns === 'status') {
      returnType = 'efw_status_t';
      returns = { kind: 'status' };
    } else if (creator.returns === 'value') {
      const port = outputs.find((item) => item.name === creator.returnPort) ?? outputs[0];
      const type = port ? cType(port.value_type) : null;
      if (!port || !type) {
        setCreateError('没有可返回的数据输出端口。');
        return;
      }
      returnType = type;
      returns = { kind: 'value', port: port.name };
    }

    let content = '';
    let revision = '';
    try {
      const data = await studioApi.file.read(path, file);
      content = data.content;
      revision = data.revision;
    } catch (failure) {
      if (!(failure instanceof RpcError && failure.code === 'NOT_FOUND')) {
        setCreateError(failure instanceof Error ? failure.message : '读取目标文件失败。');
        return;
      }
    }
    if (new RegExp(`\\b${name}\\s*\\(`).test(content)) {
      setCreateError(`文件里已经有 ${name}，请换一个函数名或直接绑定现有函数。`);
      return;
    }

    setCreating(true);
    try {
      const label = (component.label ?? component.id).replace(/"/g, '\\"');
      const signature = `${returnType} ${name}(${params.length
        ? params.map((item) => `${item.type}${item.type.endsWith('*') ? '' : ' '}${item.name}`).join(', ')
        : 'void'})`;
      const body = params.map((item) => `  (void)${item.name};`);
      body.push('  /* TODO: implement */');
      if (returnType === 'efw_status_t') body.push('  return EFW_OK;');
      else if (returnType !== 'void') body.push('  return 0;');
      const stub = [
        `/* @efw.function type=${component.type} label="${label}" */`,
        signature,
        '{',
        ...body,
        '}',
        '',
      ].join('\n');
      let next = content.replace(/\s*$/, '');
      if (returnType === 'efw_status_t' && !next.includes('efw/efw.h')) {
        next = `#include "efw/efw.h"\n${next ? `\n${next}` : ''}`;
      }
      next = next ? `${next}\n\n${stub}` : stub;
      await studioApi.file.write(path, file, next, revision);
      const args: V2BindingArg[] = params.map((item, index) => (
        item.source === 'context'
          ? { param: index, source: { kind: 'context' } }
          : { param: index, source: { kind: 'port', name: item.port } }
      ));
      onChange(component.id, creator.phase, { function: name, args, returns });
      setCreated(`已创建并绑定 ${name}${creator.file === '__new__' ? '；新文件需要在 Keil 工程中加入源码组。' : ''}`);
      setCreator(null);
    } catch (failure) {
      setCreateError(failure instanceof Error ? failure.message : '创建函数失败。');
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="v2-inspector-section" data-id="v2-binding-editor">
      <b>绑定</b>
      <p className="bp-note">init：启动配置执行一次；run：每个调度周期执行；stop：停机或启动回滚时执行一次。</p>
      <label className="bp-field">
        <span>函数范围</span>
        <select
          className="bp-select"
          value={fileFilter}
          aria-label="函数范围"
          data-id="v2-binding-file-filter"
          onChange={(event) => setFileFilter(event.target.value)}
        >
          <option value="">模块内全部文件（{moduleFiles.length}）</option>
          {moduleFiles.map((file) => <option key={file} value={file}>{file}</option>)}
        </select>
      </label>
      <p className="bp-note">函数只在父模块的 source_dir 中查找；选择具体文件可进一步收窄。</p>
      {BINDING_PHASES.map((phase) => {
        const binding = component.bindings?.[phase];
        const preview = [
          ...(contextBase ? [`${contextBase} *context`] : []),
          ...inputs.map((port) => `${cType(port.value_type) ?? port.value_type} ${port.name}`),
        ];
        return (
          <div key={phase} className="v2-binding-phase">
            <div className="v2-binding-pick">
              <label className="bp-field">
                <span>{PHASE_LABEL[phase]}</span>
                <select
                  className="bp-select"
                  value={binding?.function ?? ''}
                  aria-label={`${phase} 函数`}
                  onChange={(event) => bind(phase, event.target.value)}
                >
                  {phase !== 'run' && <option value="">未绑定</option>}
                  {available.map((fn) => <option key={fn.name} value={fn.name}>{fn.name} · {fn.file}:{fn.line}</option>)}
                  {binding && !available.some((fn) => fn.name === binding.function) && (
                    <option value={binding.function}>{binding.function}（未索引）</option>
                  )}
                </select>
              </label>
              <button className="bp-add" data-id={`v2-new-function-${phase}`}
                title={`在 ${moduleSourceDir || '模块目录'} 中编写函数`} onClick={() => openCreator(phase)}>
                编写函数
              </button>
            </div>
            {creator?.phase === phase && (
              <div className="v2-function-creator" data-id={`v2-function-creator-${phase}`}>
                <b>编写 {phase} 函数</b>
                <label className="bp-field"><span>函数名</span>
                  <input className="bp-input" value={creator.name} aria-label="新函数名"
                    data-id="v2-function-name"
                    onChange={(event) => setCreator({ ...creator, name: event.target.value })} />
                </label>
                <label className="bp-field"><span>文件</span>
                  <select className="bp-select" value={creator.file} aria-label="新函数文件"
                    data-id="v2-function-file"
                    onChange={(event) => setCreator({ ...creator, file: event.target.value })}>
                    {moduleFiles.map((file) => <option key={file} value={file}>{file}</option>)}
                    <option value="__new__">新建文件…</option>
                  </select>
                </label>
                {creator.file === '__new__' && (
                  <label className="bp-field"><span>新文件路径</span>
                    <input className="bp-input" value={creator.newFile} aria-label="新文件路径"
                      onChange={(event) => setCreator({ ...creator, newFile: event.target.value })} />
                  </label>
                )}
                <label className="bp-field"><span>返回</span>
                  <select className="bp-select" value={creator.returns} aria-label="新函数返回"
                    onChange={(event) => setCreator({ ...creator, returns: event.target.value as ReturnMode })}>
                    <option value="void">void</option>
                    <option value="status">status</option>
                    {phase === 'run' && outputs.length > 0 && <option value="value">数据输出</option>}
                  </select>
                </label>
                {creator.returns === 'value' && (
                  <label className="bp-field"><span>返回端口</span>
                    <select className="bp-select" value={creator.returnPort} aria-label="新函数返回端口"
                      onChange={(event) => setCreator({ ...creator, returnPort: event.target.value })}>
                      {outputs.map((port) => <option key={port.name} value={port.name}>{port.name}</option>)}
                    </select>
                  </label>
                )}
                <p className="bp-note">参数：{preview.length ? preview.join(', ') : 'void'}</p>
                {creator.file === '__new__' && <p className="bp-note">新建 .c 文件后，还需要在 Keil 工程里加入源码组。</p>}
                {createError && <p className="v2-message is-error" role="alert">{createError}</p>}
                <div className="v2-function-creator-actions">
                  <button className="btn primary" disabled={creating} data-id="v2-function-create"
                    onClick={() => void createFunction()}>{creating ? '写入中…' : '创建并绑定'}</button>
                  <button className="btn" disabled={creating} onClick={() => setCreator(null)}>取消</button>
                </div>
              </div>
            )}
            {binding && (
              <>
                <ReturnsEditor
                  binding={binding}
                  outputs={outputs}
                  onChange={(returns) => onChange(component.id, phase, { ...binding, returns })}
                />
                <ArgsEditor
                  binding={binding}
                  inputs={inputs}
                  props={props}
                  hasContext={!!context}
                  onChange={(args) => onChange(component.id, phase, { ...binding, args })}
                />
              </>
            )}
          </div>
        );
      })}
      {created && <p className="v2-binding-notice" data-id="v2-function-created">{created}</p>}
    </div>
  );
}

function inferReturns(fn: FunctionSymbol | undefined, outputs: V2ResolvedPort[], bindingSpec?: FunctionBindingSpec): V2FnReturns {
  if (bindingSpec?.return === 'void') return { kind: 'void' };
  if (bindingSpec?.return === 'status') return { kind: 'status' };
  if (bindingSpec?.return === 'data_output') {
    return outputs[0] ? { kind: 'value', port: bindingSpec.output ?? outputs[0].name } : { kind: 'void' };
  }
  const type = fn?.return_type.trim() ?? 'void';
  if (type === 'void') return { kind: 'void' };
  if (type.includes('status')) return { kind: 'status' };
  return outputs[0] ? { kind: 'value', port: outputs[0].name } : { kind: 'void' };
}

function ReturnsEditor({ binding, outputs, onChange }: {
  binding: V2FunctionBinding;
  outputs: V2ResolvedPort[];
  onChange: (returns: V2FnReturns) => void;
}) {
  return (
    <div className="v2-binding-row">
      <select
        className="bp-select"
        value={binding.returns.kind}
        aria-label="返回方式"
        onChange={(event) => {
          const kind = event.target.value as V2FnReturns['kind'];
          if (kind === 'value') onChange({ kind, port: binding.returns.port ?? outputs[0]?.name ?? '' });
          else onChange({ kind });
        }}
      >
        <option value="void">void</option>
        <option value="status">status</option>
        <option value="value">value</option>
      </select>
      {binding.returns.kind === 'value' && (
        <select
          className="bp-select"
          value={binding.returns.port ?? ''}
          aria-label="返回端口"
          onChange={(event) => onChange({ kind: 'value', port: event.target.value })}
        >
          <option value="">选择端口</option>
          {outputs.map((port) => <option key={port.name} value={port.name}>{port.name}</option>)}
        </select>
      )}
    </div>
  );
}

function ArgsEditor({ binding, inputs, props, hasContext, onChange }: {
  binding: V2FunctionBinding;
  inputs: V2ResolvedPort[];
  props: string[];
  hasContext: boolean;
  onChange: (args: V2BindingArg[]) => void;
}) {
  if (!binding.args.length) return <span className="bp-note">这个绑定没有参数映射。</span>;
  const encode = (source: V2ArgumentSource | undefined): string => {
    if (!source) return '';
    if (source.kind === 'port') return `port:${source.name ?? ''}`;
    if (source.kind === 'prop') return `prop:${source.name ?? ''}`;
    if (source.kind === 'output') return `output:${source.port ?? ''}`;
    return 'context';
  };
  return (
    <div className="v2-args">
      {binding.args.map((argument) => (
        <div key={argument.param} className="v2-binding-row">
          <span className="bp-note">参数 {argument.param}</span>
          <select
            className="bp-select"
            value={encode(argument.source)}
                aria-label={`参数 ${argument.param} 来源`}
            onChange={(event) => {
              const raw = event.target.value;
              const args = binding.args.filter((item) => item.param !== argument.param);
              if (raw) args.push({ param: argument.param, source: decodeSource(raw) });
              args.sort((a, b) => a.param - b.param);
              onChange(args);
            }}
          >
            <option value="">未映射</option>
            {inputs.map((port) => <option key={`port-${port.name}`} value={`port:${port.name}`}>输入 · {port.name}</option>)}
            {props.map((name) => <option key={`prop-${name}`} value={`prop:${name}`}>属性 · {name}</option>)}
            {hasContext && <option value="context">上下文</option>}
          </select>
        </div>
      ))}
    </div>
  );
}

function decodeSource(raw: string): V2ArgumentSource {
  if (raw === 'context') return { kind: 'context' };
  const [kind, value] = raw.split(':');
  if (kind === 'prop') return { kind: 'prop', name: value };
  if (kind === 'output') return { kind: 'output', port: value };
  return { kind: 'port', name: value };
}
