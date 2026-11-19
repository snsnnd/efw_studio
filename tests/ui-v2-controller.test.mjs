// v2 画布编辑纯逻辑：新增、级联删除、布局清理与撤销快照的输入约束。
// 不依赖浏览器；用 Vite 的 SSR 模块加载器直接执行 TS。
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server = null;
let controller = null;

before(async () => {
  server = await createServer({
    configFile: false,
    root: process.cwd(),
    logLevel: 'silent',
    appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
  });
  controller = await server.ssrLoadModule('/ui/components/v2BlueprintController.ts');
});

after(async () => {
  if (server) await server.close();
});

function doc(model = null) {
  return {
    model: model ?? {
      version: 2,
      name: 'edit_demo',
      tick_ms: 1,
      platform: { kind: 'host', profile: 'host_default' },
      components: [
        { id: 'm', type: 'module', source_dir: 'src/m' },
        { id: 'tick', type: 'task.tick', parent: 'm', props: { period_ms: 10 } },
        { id: 'child', type: 'sensor.custom', parent: 'm' },
        { id: 'other', type: 'module', source_dir: 'src/other', init_after: ['m'] },
      ],
      links: [
        { id: 'l1', kind: 'connection', channel: 'event', from: { node: 'tick', port: 'tick' }, to: { node: 'child', port: 'run' } },
        { id: 'l2', kind: 'connection', channel: 'event', from: { node: 'other', port: 'x' }, to: { node: 'tick', port: 'run' } },
      ],
    },
    layout: {
      version: 1,
      nodes: {
        m: { x: 40, y: 40 },
        tick: { x: 280, y: 40 },
        child: { x: 280, y: 160 },
        other: { x: 40, y: 160 },
      },
      views: { m: { tx: 10, ty: 20, scale: 1 } },
    },
  };
}

test('新增模块和任务使用全局唯一 ID 与空闲布局位置', () => {
  const first = controller.addComponent(doc(), undefined, 'module');
  assert.equal(first.error, undefined);
  assert.equal(first.id, 'module');
  assert.equal(first.component.type, 'module');
  assert.equal(first.component.source_dir, 'src/module');
  assert.deepEqual(first.layout.nodes.module, { x: 280, y: 40 });

  const second = controller.addComponent(first, undefined, 'module');
  assert.equal(second.id, 'module_2');

  const tick = controller.addComponent(first, 'm', 'task.tick', { tickMs: 3 });
  assert.equal(tick.id, 'task_tick');
  assert.equal(tick.component.parent, 'm');
  assert.deepEqual(tick.component.props, { period_ms: 12, deadline_ms: 12 });
});

test('新增节点校验图层作用域', () => {
  assert.match(controller.addComponent(doc(), undefined, 'task.tick').error, /模块内部/);
  assert.match(controller.addComponent(doc(), 'm', 'module').error, /主蓝图/);
  assert.match(controller.addComponent(doc(), 'm', 'unknown.node').error, /未知/);
});

test('删除模块级联子节点、连线、布局、视图和 init_after', () => {
  const result = controller.deleteNodes(doc(), ['m']);
  assert.deepEqual(new Set(result.removed), new Set(['m', 'tick', 'child']));
  assert.deepEqual(result.model.components.map((item) => item.id), ['other']);
  assert.deepEqual(result.model.components[0].init_after, []);
  assert.deepEqual(result.model.links, []);
  assert.deepEqual(Object.keys(result.layout.nodes), ['other']);
  assert.deepEqual(result.layout.views, {});
});

test('删除普通节点只清理自身与相关连线', () => {
  const result = controller.deleteNodes(doc(), ['child']);
  assert.deepEqual(result.removed, ['child']);
  assert.deepEqual(result.model.links.map((item) => item.id), ['l2']);
  assert.equal(result.layout.views.m.scale, 1);
  assert.ok(result.layout.nodes.tick);
});

test('删除不存在的节点不产生空编辑', () => {
  const result = controller.deleteNodes(doc(), ['ghost']);
  assert.deepEqual(result.removed, []);
  assert.equal(result.model.components.length, 4);
});

test('删除连线与批量移动只改布局', () => {
  const once = controller.deleteLink(doc(), 'l1');
  assert.deepEqual(once.model.links.map((item) => item.id), ['l2']);
  assert.equal(controller.deleteLink(doc(), 'missing'), null);

  const base = doc();
  const moved = controller.moveNodes(base.layout, { m: { x: 100, y: 120 }, tick: { x: 340, y: 120 } });
  assert.deepEqual(moved.nodes.m, { x: 100, y: 120 });
  assert.deepEqual(moved.nodes.tick, { x: 340, y: 120 });
  assert.deepEqual(base.layout.nodes.m, { x: 40, y: 40 }, '原布局必须保持不可变');
});

test('新增状态机节点总是产生合法的初始状态组合', () => {
  const empty = doc({
    version: 2,
    name: 'state_demo',
    tick_ms: 1,
    platform: { kind: 'host', profile: 'host_default' },
    components: [{ id: 'm', type: 'module', source_dir: 'src/m' }],
    links: [],
  });
  const first = controller.addComponent(empty, 'm', 'state.state');
  assert.equal(first.component.props.initial, true);
  const second = controller.addComponent(first, 'm', 'state.state');
  assert.equal(second.component.props.initial, false);
});
