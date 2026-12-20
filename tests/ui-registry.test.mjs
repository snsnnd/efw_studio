import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server = null;
let getNodeType = null;
let getPropertySpecs = null;
let nodeTypesFor = null;
let NODE_TYPES = null;

before(async () => {
  server = await createServer({
    configFile: false,
    root: process.cwd(),
    logLevel: 'silent',
    appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
  });
  ({ getNodeType, getPropertySpecs, nodeTypesFor, NODE_TYPES } = await server.ssrLoadModule('/ui/registry/ComponentRegistry.ts'));
});

after(async () => {
  if (server) await server.close();
});

test('registry 按 component_registry.json 顺序提供检查器属性元数据', () => {
  const spec = getNodeType('task.tick');
  assert.ok(spec);
  assert.equal(spec.label, '调度入口');
  assert.deepEqual(spec.props.map((item) => item.name), [
    'period_ms', 'deadline_ms', 'budget_us', 'criticality', 'overrun_policy', 'callback_failure_policy',
  ]);
  assert.deepEqual(spec.props.find((item) => item.name === 'criticality').options, ['best_effort', 'normal', 'safety']);
  assert.equal(spec.props.find((item) => item.name === 'period_ms').unit, 'ms');
  assert.equal(getNodeType('system.action').functionBinding?.property, 'run_fn');
});

test('palette 覆盖注册表全部组件，并使用组件自身的分类', () => {
  const types = NODE_TYPES.map((item) => item.type);
  assert.equal(types.length, 25);
  for (const type of [
    'hal.gpio_in', 'sensor.imu', 'sensor.encoder', 'input.command', 'control.line',
    'actuator.motor', 'ui.display', 'ui.service', 'telemetry.command', 'telemetry.publish',
    'control.pid', 'filter.moving_average',
  ]) {
    assert.ok(types.includes(type), `${type} 必须出现在组件库`);
  }
  assert.equal(getNodeType('task.tick').category, '系统结构');
  assert.equal(getNodeType('state.branch').label, '状态判定');
  assert.equal(getNodeType('control.pid').role, 'algorithm');
  assert.equal(getNodeType('control.pid').props.find((item) => item.name === 'anti_windup').kind, 'bool');
  assert.deepEqual([...new Set(NODE_TYPES.map((item) => item.category))],
    ['系统结构', '输入设备', '处理逻辑', '输出设备', '通信', '状态机', '算法']);
});

test('registry 保留未出现在主文档 components 中的属性元数据', () => {
  const props = getPropertySpecs('event.subscriber');
  assert.deepEqual(props.map((item) => item.name), ['topic_ref', 'payload_type']);
  assert.equal(getNodeType('not-a-real-component'), undefined);
});

test('palette scope 仍限制新增节点所在图层', () => {
  assert.ok(nodeTypesFor(undefined).every((item) => item.scope === 'root' || item.scope === 'both'));
  assert.ok(nodeTypesFor('module-1').every((item) => item.scope === 'module' || item.scope === 'both'));
});
