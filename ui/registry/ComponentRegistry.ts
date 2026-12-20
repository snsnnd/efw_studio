import registryDocument from '../../component_registry.json';

export type PropertyKind = 'text' | 'number' | 'bool' | 'select';

export interface PropertySpec {
  name: string;
  kind: PropertyKind;
  label: string;
  default?: string | number | boolean;
  options?: string[];
  min?: number;
  max?: number;
  step?: number;
  unit?: string;
  hint?: string;
}

export interface FunctionBindingSpec {
  property?: string;
  context?: string;
  parameters?: string;
  return?: string;
  output?: string;
}

export interface NodeTypeSpec {
  type: string;
  label: string;
  description?: string;
  category: string;
  scope: 'root' | 'module' | 'both';
  role?: string;
  executionKind?: string;
  props: readonly PropertySpec[];
  functionBinding?: FunctionBindingSpec;
}

interface RegistryComponent extends RegistryDocument {
  label?: string;
  description?: string;
  category?: string;
  role?: string;
  props?: PropertySpec[];
  function_binding?: FunctionBindingSpec;
}

interface RegistryDocument {
  id?: string;
  categories?: unknown;
  components?: Record<string, RegistryComponent>;
}

const componentFiles = import.meta.glob('../../component_registry/**/*.json', {
  eager: true,
  import: 'default',
}) as Record<string, RegistryComponent>;
const COMPONENTS: Record<string, RegistryComponent> = Object.values(componentFiles)
  .filter((item) => typeof item.id === 'string')
  .reduce<Record<string, RegistryComponent>>((result, item) => {
    const previous = result[item.id!];
    result[item.id!] = {
      ...previous,
      ...item,
      props: item.props ?? previous?.props,
      function_binding: item.function_binding ?? previous?.function_binding,
    };
    return result;
  }, {
    ...(registryDocument.components as Record<string, RegistryComponent>),
  });

/** 只有这些组件能放在主蓝图；其余都是模块内部组件。 */
const ROOT_ONLY = new Set(['module', 'event.topic']);

/** 注册表是分类型和顺序的唯一来源；前端不再维护第二份组件清单。 */
const categoryOf = new Map<string, string>();
const orderOf = new Map<string, number>();
if (Array.isArray(registryDocument.categories)) {
  for (const entry of registryDocument.categories) {
    if (!Array.isArray(entry) || typeof entry[0] !== 'string' || !Array.isArray(entry[1])) continue;
    for (const type of entry[1]) {
      if (typeof type !== 'string') continue;
      if (!categoryOf.has(type)) categoryOf.set(type, entry[0]);
      if (!orderOf.has(type)) orderOf.set(type, orderOf.size);
    }
  }
}
for (const [type, component] of Object.entries(COMPONENTS)) {
  if (typeof component.category === 'string' && component.category) categoryOf.set(type, component.category);
  if (!orderOf.has(type)) orderOf.set(type, orderOf.size);
}

export const NODE_TYPES: readonly NodeTypeSpec[] = [...orderOf.entries()]
  .sort((left, right) => left[1] - right[1])
  .map(([type]) => {
    const metadata = COMPONENTS[type];
    return {
      type,
      category: categoryOf.get(type) ?? '其他',
      scope: ROOT_ONLY.has(type) ? 'root' as const : 'module' as const,
      label: metadata?.label ?? type,
      description: metadata?.description,
      role: metadata?.role,
      props: metadata?.props ?? [],
      functionBinding: metadata?.function_binding,
    };
  });

/** 工程级组件来自后端合并注册表；内置组件仍使用静态元数据。 */
export function projectNodeTypes(
  components: readonly import('../types').ComponentCatalogEntry[],
): NodeTypeSpec[] {
  return components.filter((item) => !item.builtin).map((item) => ({
    type: item.id,
    label: item.label || item.id,
    description: item.description,
    category: item.category || '工程组件',
    scope: 'module' as const,
    role: item.role,
    executionKind: item.execution_kind,
    props: item.props.map((prop) => ({
      name: prop.name,
      kind: prop.kind,
      label: prop.label,
      default: prop.default,
      options: prop.options,
      min: prop.min,
      max: prop.max,
      step: prop.step,
      unit: prop.unit,
      hint: prop.hint,
    })),
  }));
}

/** Registry metadata drives the inspector; semantic ports still come from resolved. */
export function getNodeType(type: string): NodeTypeSpec | undefined {
  return NODE_TYPES.find((item) => item.type === type);
}

export function nodeTypesFor(graphId: string | undefined): NodeTypeSpec[] {
  const scope = graphId ? 'module' : 'root';
  return NODE_TYPES.filter((item) => item.scope === scope || item.scope === 'both');
}

export function getPropertySpecs(type: string): readonly PropertySpec[] {
  return getNodeType(type)?.props ?? COMPONENTS[type]?.props ?? [];
}
