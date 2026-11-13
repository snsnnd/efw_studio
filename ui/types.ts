// 与后端字段一一对应（docs/ARCHITECTURE.md §4）。界面只读这些结构，不自行推导。
// file/line：C 签名诊断附带的跳转坐标（efw.json 诊断没有这两项）。
import type { PortValueType } from './registry';
export interface Diagnostic {
  level: 'error' | 'warn' | 'info';
  at: string;
  message: string;
  hint: string;
  file?: string;
  line?: number;
}
export interface FunctionParam { name: string; type: string; value_type: PortValueType; context?: boolean; context_type?: string }
export interface FunctionPropertyAccess { name: string; type: string; value_type: PortValueType; mode: 'read' | 'write' | 'read_write'; line: number }
export interface FunctionProperty {
  name: string;
  label: string;
  type: string;
  value_type: PortValueType;
  value: number | boolean | null;
  min?: number;
  max?: number;
  step?: number;
  unit?: string;
  hint?: string;
  variable: string;
  file: string;
  function: string;
  status: 'ok' | 'missing' | 'ambiguous';
  line?: number;
  col?: number;
}
export interface FunctionAnnotation { exposed?: boolean; type?: string; label?: string; context?: string }
export interface FunctionSymbol {
  name: string;
  return_type: string;
  value_type: PortValueType;
  params: FunctionParam[];
  file: string;
  scope: string;
  line: number;
  kind: 'def' | 'decl';
  property_accesses?: FunctionPropertyAccess[];
  properties?: FunctionProperty[];
  efw?: FunctionAnnotation;
}
export interface TypeField { name: string; type: string; value_type: PortValueType }
export interface TypeSymbol { name: string; kind: 'struct' | 'union'; fields: TypeField[]; file: string; scope: string; line: number }
export interface RuntimeTask { id: string; type: 'task.init' | 'task.tick'; parent: string | null; period_ms: number | null }
export interface RuntimeTopic {
  id: string;
  name: string | null;
  payload_type: string;
  payload_c_type: string | null;
  publishers: string[];
  subscribers: string[];
}
export interface RuntimeManifest { tick_ms: number | null; tasks: RuntimeTask[]; topics: RuntimeTopic[] }
export interface Analysis {
  ok: boolean;
  hash: string;
  diagnostics: Diagnostic[];
  functions?: FunctionSymbol[];
  types?: TypeSymbol[];
  runtime_manifest?: RuntimeManifest;
}
export interface PlatformInfo {
  kind: 'stm32' | string;
  generator?: string;
  ioc?: string | null;
  keil_project?: string | null;
  device?: string;
  cube_version?: string;
  toolchain?: string;
  source_roots?: string[];
  scan_roots?: string[];
  include_roots?: string[];
}
export interface Opened {
  path: string;
  name: string;
  model: Record<string, unknown>;
  revision: string;
  files: string[];
  directories: string[];
  generated: string[];
  functions: FunctionSymbol[];
  types: TypeSymbol[];
  index?: { fresh: boolean; pending: string[]; removed: string[] };
  platform?: PlatformInfo;
}
export interface FileData { name: string; content: string; revision: string }

// ---- 模型 schema v1（与架构文档 §6.8、后端 _model_diagnostics 一一对应）----
export type SignalType = 'f32' | 'i16' | 'i32' | 'i8' | 'u16' | 'u32' | 'u8';
export interface Signal { id: string; label?: string; type: SignalType; init?: number }
export interface ModelEvent { id: string; label?: string }
export type FlowStep =
  | { kind: 'set'; signal: string; value: number }
  | { kind: 'toggle'; signal: string }
  | { kind: 'call'; fn: string };
export interface Flow { id: string; label?: string; period_ms: number; steps: FlowStep[] }
export interface MachineState { id: string; label?: string }
export interface Transition { from: string; to: string; on?: string }
export interface Machine { id: string; label?: string; initial: string; states: MachineState[]; transitions?: Transition[] }

// ---- 架构图（Qt 方案的组件模型；契约见 ui/registry.ts）----
export interface ComponentNode {
  id: string;
  type: string;
  label?: string;
  parent?: string;   // 父模块 id；缺省 = 主蓝图层级
  x?: number;
  y?: number;
  source_dir?: string;
  props?: Record<string, number | string | undefined>;
}
export interface ComponentLink { from: string; to: string } // "节点.端口"
export interface EfwModel {
  version: number;
  name: string;
  tick_ms?: number;
  platform?: PlatformInfo;
  // Legacy read-only fields. Blueprint serialization does not write them.
  signals?: Signal[];
  events?: ModelEvent[];
  flows?: Flow[];
  machines?: Machine[];
  components?: ComponentNode[];
  links?: ComponentLink[];
}

// ---- project.search ----
export interface SearchMatch { line: number; col: number; len: number; text: string }
export interface SearchFile { name: string; matches: SearchMatch[] }
export interface SearchResult { files: SearchFile[]; total: number; truncated: boolean }
