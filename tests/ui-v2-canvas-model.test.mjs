// v2 画布纯逻辑契约：resolved 提供端口，model/layout 提供语义和视图。
// 通过 Vite SSR 加载 TypeScript，避免依赖浏览器或 React。
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server = null;
let canvas = null;

before(async () => {
  server = await createServer({
    configFile: false,
    root: process.cwd(),
    logLevel: 'silent',
    appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
  });
  canvas = await server.ssrLoadModule('/ui/components/v2CanvasModel.ts');
});

after(async () => {
  if (server) await server.close();
});

function fixture() {
  return {
    model: {
      version: 2,
      components: [
        { id: 'm', type: 'module', label: 'Main' },
        { id: 'tick', type: 'task.tick', parent: 'm' },
        { id: 'sensor', type: 'sensor.custom', parent: 'm' },
        { id: 'other', type: 'module' },
      ],
      links: [
        { id: 'visible', kind: 'connection', channel: 'event', from: { node: 'tick', port: 'tick' }, to: { node: 'sensor', port: 'run' } },
        { id: 'outside', kind: 'connection', channel: 'event', from: { node: 'other', port: 'run' }, to: { node: 'm', port: 'run' } },
      ],
    },
    resolved: {
      nodes: [
        { id: 'm', type: 'module', role: 'module', inputs: [], outputs: [] },
        { id: 'tick', type: 'task.tick', task_id: 'task_tick', inputs: [], outputs: [{ name: 'tick', channel: 'event', value_type: 'void' }] },
        { id: 'sensor', type: 'sensor.custom', inputs: [{ name: 'run', channel: 'event', value_type: 'void', required: true }], outputs: [{ name: 'value', label: 'Value', channel: 'data', value_type: 'f32' }] },
        { id: 'other', type: 'module', inputs: [{ name: 'not-visible', channel: 'event', value_type: 'void' }], outputs: [] },
      ],
    },
    layout: {
      version: 1,
      nodes: { tick: { x: 100, y: 120 } },
      views: { m: { tx: 12, ty: 24, scale: 1.5 } },
    },
  };
}

test('只显示当前图层，并且端口来自 resolved', () => {
  const input = fixture();
  const result = canvas.buildCanvasModel({ ...input, graphId: 'm' });

  assert.deepEqual(result.nodes.map((node) => node.id), ['sensor', 'tick']);
  assert.deepEqual(result.links.map((link) => link.id), ['visible']);
  assert.deepEqual(result.view, { tx: 12, ty: 24, scale: 1.5 });
  assert.deepEqual(result.nodes.find((node) => node.id === 'tick').outputs[0], {
    name: 'tick', label: 'tick', channel: 'event', valueType: 'void', required: false,
    slotId: undefined, topicId: undefined,
  });
  assert.equal(result.nodes.find((node) => node.id === 'sensor').inputs[0].required, true);
  assert.equal(result.nodes.find((node) => node.id === 'sensor').outputs[0].valueType, 'f32');
});

test('缺少 resolved 时不伪造端口，但仍保留 model 节点和布局', () => {
  const input = fixture();
  const result = canvas.buildCanvasModel({ ...input, resolved: null, graphId: 'm' });
  const sensor = result.nodes.find((node) => node.id === 'sensor');

  assert.ok(sensor);
  assert.deepEqual(sensor.inputs, []);
  assert.deepEqual(sensor.outputs, []);
  assert.deepEqual(result.nodes.find((node) => node.id === 'tick'), {
    id: 'tick', type: 'task.tick', label: 'tick', parent: 'm', x: 100, y: 120,
    taskId: undefined, role: undefined, collapsed: undefined, inputs: [], outputs: [],
    bindingStatus: undefined, errorCount: 0, warnCount: 0,
  });
});

test('诊断只计入对应节点/连线和全局计数', () => {
  const input = fixture();
  const diagnostics = [
    { id: 'd1', level: 'error', node_id: 'sensor' },
    { id: 'd2', level: 'warn', node_id: 'sensor' },
    { id: 'd3', level: 'error', link_id: 'visible' },
    { id: 'd4', level: 'info', node_id: 'sensor' },
  ];
  const result = canvas.buildCanvasModel({ ...input, graphId: 'm', diagnostics });

  assert.deepEqual(result.nodes.find((node) => node.id === 'sensor').errorCount, 1);
  assert.deepEqual(result.nodes.find((node) => node.id === 'sensor').warnCount, 1);
  assert.deepEqual(result.links.find((link) => link.id === 'visible').errorCount, 1);
  assert.equal(result.errorCount, 2);
  assert.equal(result.warnCount, 1);
});

test('布局和连线辅助函数保持不可变，并生成稳定 ID', () => {
  const input = fixture();
  const moved = canvas.withNodePosition(input.layout, 'sensor', 300, 400);
  const viewed = canvas.withView(input.layout, 'm', { tx: 1, ty: 2, scale: 0.75 });

  assert.equal(input.layout.nodes.sensor, undefined);
  assert.equal(input.layout.views.m.scale, 1.5);
  assert.deepEqual(moved.nodes.sensor, { x: 300, y: 400 });
  assert.deepEqual(viewed.views.m, { tx: 1, ty: 2, scale: 0.75 });
  assert.equal(canvas.uniqueLinkId(input.model), 'link_1');
  assert.deepEqual(canvas.portPosition({ x: 10, y: 20, inputs: [], outputs: [] }, 'out', 0), { x: 230, y: 80 });
});

test('诊断节点按真实 parent 定位；根模块不误进入内部', () => {
  const { model, resolved } = fixture();
  const original = structuredClone(model);
  assert.deepEqual(canvas.resolveCanvasTarget(model, resolved, { nodeId: 'm' }), { kind: 'node', id: 'm', graphId: undefined, nodeIds: ['m'] });
  assert.deepEqual(canvas.resolveCanvasTarget(model, resolved, { nodeId: 'sensor' }), { kind: 'node', id: 'sensor', graphId: 'm', nodeIds: ['sensor'] });
  model.components.push({ id: 'nested', type: 'module', parent: 'm' }, { id: 'child', type: 'task.tick', parent: 'nested' });
  assert.equal(canvas.resolveCanvasTarget(model, resolved, { nodeId: 'nested' }).graphId, 'm');
  assert.equal(canvas.resolveCanvasTarget(model, resolved, { nodeId: 'child' }).graphId, 'nested');
  assert.deepEqual(model.components.slice(0, original.components.length), original.components);
});

test('连线诊断只定位可绘制边，缺端口或跨层则定位有效端点', () => {
  const { model, resolved } = fixture();
  assert.deepEqual(canvas.resolveCanvasTarget(model, resolved, { linkId: 'visible' }), {
    kind: 'link', id: 'visible', graphId: 'm', nodeIds: ['tick', 'sensor'],
  });
  resolved.nodes.find((node) => node.id === 'other').outputs = [{ name: 'run', channel: 'event', value_type: 'void' }];
  resolved.nodes.find((node) => node.id === 'm').inputs = [{ name: 'run', channel: 'event', value_type: 'void' }];
  assert.deepEqual(canvas.resolveCanvasTarget(model, resolved, { linkId: 'outside' }), {
    kind: 'link', id: 'outside', graphId: undefined, nodeIds: ['other', 'm'],
  });
  const fallback = canvas.resolveCanvasTarget(model, null, { linkId: 'visible' });
  assert.equal(fallback.kind, 'node');
  assert.equal(fallback.id, 'tick');
  assert.match(fallback.message, /端点/);
  model.links.push({ id: 'mixed', from: { node: 'm', port: 'run' }, to: { node: 'sensor', port: 'run' } });
  assert.equal(canvas.resolveCanvasTarget(model, resolved, { linkId: 'mixed' }).id, 'm');
  model.links.push({ id: 'missing', from: { node: 'ghost', port: 'run' }, to: { node: 'sensor', port: 'run' } });
  assert.equal(canvas.resolveCanvasTarget(model, resolved, { nodeId: 'ghost', linkId: 'missing' }).id, 'sensor');
});

test('无效诊断目标不等同于根图层，不推导端口或修改模型', () => {
  const { model, resolved } = fixture();
  model.components.push({ id: 'orphan', type: 'task.tick', parent: 'ghost' }, { id: 'bad_parent', type: 'task.tick', parent: 'sensor' });
  const before = structuredClone(model);
  for (const target of [{}, { nodeId: 'ghost' }, { nodeId: 'orphan' }, { nodeId: 'bad_parent' }, { linkId: 'ghost' }]) {
    assert.equal(canvas.resolveCanvasTarget(model, resolved, target), null);
  }
  assert.equal(canvas.resolveCanvasTarget({ components: [null, {}], links: [null, {}] }, null, { linkId: 'ghost' }), null);
  assert.deepEqual(model, before);
  assert.equal(canvas.nodeHeight({ inputs: [], outputs: [] }), canvas.NODE_HEAD + canvas.NODE_ROW + canvas.NODE_PAD);
  assert.ok(canvas.NODE_PAD >= 24, '节点底部应为 ID 留出真实空间');
});
