// 与后端字段一一对应（docs/ARCHITECTURE.md §4）。界面只读这些结构，不自行推导。
// file/line：C 签名诊断附带的跳转坐标（efw.json 诊断没有这两项）。
export type PortValueType = 'unknown' | 'void' | 'bool' | 'i8' | 'u8' | 'i16' | 'u16' | 'i32' | 'u32' | 'f32' | `struct:${string}`;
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
  model_version?: number | null;
  mode?: 'legacy' | 'v2' | 'unsupported';
  layout?: BlueprintLayout;
  layout_revision?: string;
  layout_error?: { code: string; message: string } | null;
  layout_warnings?: LayoutWarning[];
  capabilities?: { blueprint_save?: boolean; layout?: boolean };
  revision: string;
  files: string[];
  directories: string[];
  generated: string[];
  functions: FunctionSymbol[];
  types: TypeSymbol[];
  index?: { fresh: boolean; pending: string[]; removed: string[] };
  platform?: PlatformInfo;
}
export interface LayoutNode { x: number; y: number; collapsed?: boolean }
export interface LayoutView { tx: number; ty: number; scale: number }
export interface BlueprintLayout {
  version: 1;
  nodes: Record<string, LayoutNode>;
  views: Record<string, LayoutView>;
}
export interface LayoutWarning { code: string; message: string; node_id?: string }
export interface FileData { name: string; content: string; revision: string }

// ---- 蓝图 v2：迁移、检查与生成 DTO ----
export interface V2Diagnostic {
  id: string;
  code: string;
  level: 'error' | 'warn' | 'info';
  phase: string;
  message: string;
  hint: string;
  file: string;
  json_pointer?: string | null;
  node_id?: string | null;
  link_id?: string | null;
  port?: string | null;
  line?: number | null;
  col?: number | null;
  reason?: string;
  subject?: string;
}
export interface BuildCheck {
  id: string;
  status: 'ok' | 'warning' | 'error' | 'skipped';
  severity: 'ok' | 'warning' | 'error' | 'skipped';
  message: string;
  hint: string;
}
export interface BuildDoctor {
  ok: boolean;
  platform: {
    kind: string;
    profile?: string | null;
    backend: string;
    project_file?: string | null;
    target?: string | null;
    compiler?: string | null;
  };
  tools: {
    cmake?: string | null;
    efw_root?: string;
    uv4?: string | null;
    armclang?: string | null;
    keil_packs?: string | null;
  };
  checks: BuildCheck[];
  diagnostics: BuildDiagnostic[];
}
export interface BuildDiagnostic {
  file: string | null;
  line: number | null;
  column: number | null;
  severity: 'error' | 'warning' | 'info';
  message: string;
  code: string | null;
  source: string;
  raw: string;
}
export interface MigrationPreview {
  project: string;
  source_version: number | null;
  model_version?: number | null;
  changed: boolean;
  ready: boolean;
  token: string;
  counts: { components_in: number; components_out: number; links_in: number; links_out: number; types: number };
  check_ok: boolean | null;
  candidate: Record<string, unknown> | null;
  layout: Record<string, unknown> | null;
  diagnostics: V2Diagnostic[];
}
export interface MigrationCommit {
  project: string;
  mode: 'apply';
  status: 'applied' | 'already-applied' | 'noop' | 'blocked' | 'invalid';
  operation_id: string | null;
  token: string;
  backup: string | null;
  files: { path: string; sha256: string }[];
  check_ok: boolean | null;
  diagnostics: V2Diagnostic[];
}
export interface V2Check {
  api_version: number;
  model_version: number;
  ok: boolean;
  input_fingerprint: string | null;
  semantic_hash: string | null;
  request_hash: string | null;
  diagnostics: V2Diagnostic[];
  resolved: Record<string, unknown> | null;
  plan: { task_order?: string[]; [key: string]: unknown } | null;
}
export interface V2Preview {
  ok: boolean;
  token: string | null;
  input_fingerprint: string | null;
  files: { name: string; sha256: string; content: string }[];
  diagnostics: V2Diagnostic[];
}
export interface V2Commit {
  ok: boolean;
  replayed?: boolean;
  token: string | null;
  files: { name: string; sha256: string }[];
  generated?: string[];
  diagnostics: V2Diagnostic[];
}

// ---- 蓝图 v2 画布（resolved 只读，坐标来自 layout.json）----
export interface V2ResolvedPort {
  name: string;
  label?: string;
  channel: 'data' | 'event';
  value_type: string;
  required?: boolean;
  slot_id?: string;
  topic_id?: string;
}
export interface V2ResolvedNode {
  id: string;
  type: string;
  role?: string;
  props?: Record<string, unknown>;
  inputs?: V2ResolvedPort[];
  outputs?: V2ResolvedPort[];
  binding_status?: string;
  parent?: string;
  task_id?: string;
  init_after?: string[];
}
export interface V2Resolved {
  version?: number;
  nodes?: V2ResolvedNode[];
  [key: string]: unknown;
}
export interface V2LinkRef { node: string; port: string }
export interface V2Link {
  id: string;
  kind: 'connection' | 'transition';
  channel: 'data' | 'event';
  from: V2LinkRef;
  to: V2LinkRef;
  read?: 'current' | 'previous';
  priority?: number;
}
export interface V2LinkCheck {
  ok: boolean;
  channel: 'data' | 'event';
  link: V2Link;
  from: V2ResolvedPort | null;
  to: V2ResolvedPort | null;
  diagnostics: V2Diagnostic[];
}
export interface BlueprintSaveResult {
  saved: boolean;
  operation_id: string;
  revisions: Record<string, string>;
  analysis: V2Check | null;
  analysis_error?: { code: string; message: string };
  replayed?: boolean;
}
export interface V2ArgumentSource {
  kind: 'context' | 'prop' | 'port' | 'output';
  name?: string;
  port?: string;
}
export interface V2BindingArg { param: number; source: V2ArgumentSource }
export interface V2FnReturns { kind: 'void' | 'status' | 'value'; port?: string }
export interface V2FunctionBinding {
  function: string;
  args: V2BindingArg[];
  returns: V2FnReturns;
}
export interface V2Bindings {
  init?: V2FunctionBinding;
  run?: V2FunctionBinding;
  stop?: V2FunctionBinding;
}
export interface V2DeclaredPort { name: string; value_type: string; label?: string }
export interface V2ModelComponent {
  id: string;
  type: string;
  label?: string;
  parent?: string;
  source_dir?: string;
  init_after?: string[];
  ports?: { inputs?: V2DeclaredPort[]; outputs?: V2DeclaredPort[] };
  props?: Record<string, string | number | boolean>;
  bindings?: V2Bindings;
  context?: { c_type: string; header: string; initial?: Record<string, number | boolean> };
}


// ---- project.search ----
export interface SearchMatch { line: number; col: number; len: number; text: string }
export interface SearchFile { name: string; matches: SearchMatch[] }
export interface SearchResult { files: SearchFile[]; total: number; truncated: boolean }
