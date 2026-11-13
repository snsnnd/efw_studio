// component_registry.json 是前后端唯一组件契约来源。
import registryData from '../component_registry.json';

export type PortChannel = 'data' | 'event';
export type PortValueType = 'unknown' | 'void' | 'bool' | 'i8' | 'u8' | 'i16' | 'u16' | 'i32' | 'u32' | 'f32' | `struct:${string}`;
export interface PortSpec { name: string; channel: PortChannel; value_type: PortValueType; label: string; topic?: string }

export function portValueTypeForC(type: string): PortValueType {
  const normalized = type.replace(/\s+/g, ' ').trim().replace(/^const /, '');
  const aliases: Record<string, PortValueType> = {
    bool: 'bool', _Bool: 'bool', char: 'i8', int8_t: 'i8', 'signed char': 'i8',
    'unsigned char': 'u8', uint8_t: 'u8', short: 'i16', 'short int': 'i16', int16_t: 'i16',
    'unsigned short': 'u16', 'unsigned short int': 'u16', uint16_t: 'u16', int: 'i32', 'signed int': 'i32', int32_t: 'i32',
    'unsigned int': 'u32', uint32_t: 'u32', float: 'f32', void: 'void',
  };
  if (aliases[normalized]) return aliases[normalized];
  if (normalized.startsWith('struct ') && !normalized.includes('*')) return `struct:${normalized.slice(7).trim() || 'unknown'}`;
  return 'unknown';
}

export type PropKind = 'number' | 'text' | 'select';
export interface PropSpec {
  name: string;
  kind: PropKind;
  label: string;
  default?: number | string;
  options?: string[];
  unit?: string;
  min?: number;
  max?: number;
  step?: number;
  hint?: string;
}
export interface FunctionBinding {
  property: string;
  context?: 'first_record_pointer';
  parameters: 'data_inputs' | 'none';
  return: 'data_output' | 'void';
  output?: string;
}
export interface ComponentContract { label: string; inputs: PortSpec[]; outputs: PortSpec[]; props: PropSpec[]; function_binding?: FunctionBinding }

const data = registryData as unknown as {
  categories: [string, string[]][];
  components: Record<string, ComponentContract>;
};
export const CATEGORIES = data.categories;
export const COMPONENTS = data.components;

export const CATEGORY_COLOR: Record<string, string> = {
  系统结构: 'var(--bp-proc)',
  输入设备: 'var(--bp-in)',
  处理逻辑: 'var(--bp-proc)',
  输出设备: 'var(--bp-out)',
  通信: 'var(--bp-event)',
  状态机: 'var(--bp-fsm)',
};

export function categoryOf(type: string): string {
  for (const [cat, types] of CATEGORIES) if (types.includes(type)) return cat;
  return '其他';
}
