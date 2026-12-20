// v2 画布交互辅助：只测试前端预检和高频布局，不重复 Service 的蓝图语义。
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

function model() {
  return {
    version: 2,
    name: 'edit_demo',
    tick_ms: 1,
    platform: { kind: 'host', profile: 'host_default' },
    components: [
      { id: 'm', type: 'module', source_dir: 'src/m' },
      { id: 'module', type: 'module', source_dir: 'src/module' },
    ],
    links: [],
  };
}

test('创建预检只负责作用域和 ID 建议，不生成模型默认值', () => {
  const first = controller.prepareComponentInsert(model(), undefined, 'module');
  assert.equal(first.error, undefined);
  assert.equal(first.id, 'module_2');

  const nested = controller.prepareComponentInsert(model(), 'm', 'task.tick');
  assert.equal(nested.error, undefined);
  assert.equal(nested.id, 'task_tick');
});

test('创建预检拒绝错误图层，但不替代后端语义校验', () => {
  assert.match(controller.prepareComponentInsert(model(), undefined, 'task.tick').error, /模块内部/);
  assert.match(controller.prepareComponentInsert(model(), 'm', 'module').error, /主蓝图/);
  assert.match(controller.prepareComponentInsert(model(), 'm', 'unknown.node').error, /未知/);
});

test('批量移动只负责不可变的交互布局草稿', () => {
  const layout = {
    version: 1,
    nodes: { m: { x: 40, y: 40 }, tick: { x: 280, y: 40 } },
    views: {},
  };
  const moved = controller.moveNodes(layout, { m: { x: 100, y: 120 }, tick: { x: 340, y: 120 } });
  assert.deepEqual(moved.nodes.m, { x: 100, y: 120 });
  assert.deepEqual(moved.nodes.tick, { x: 340, y: 120 });
  assert.deepEqual(layout.nodes.m, { x: 40, y: 40 }, '原布局必须保持不可变');
});
