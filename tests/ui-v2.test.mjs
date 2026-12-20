// v2 Studio e2e：显式检查、只读执行计划、生成预览与提交。
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { mkdtempSync, rmSync, cpSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'vite';
import react from '@vitejs/plugin-react';
import { chromium } from 'playwright';
import { efwBridge } from '../tools/bridge.mjs';

const work = mkdtempSync(join(tmpdir(), 'efw-ui-v2-'));
let server = null;
let base = '';
let browser = null;

async function rpc(method, params) {
  const response = await fetch(`${base}/rpc`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ method, params }),
  });
  return response.json();
}

async function createProject(name, model) {
  const path = join(work, name);
  const created = await rpc('project.create', { path, name });
  assert.equal(created.error, undefined, JSON.stringify(created.error));
  const current = await rpc('file.read', { path, name: 'efw.json' });
  const written = await rpc('file.write', {
    path,
    name: 'efw.json',
    content: JSON.stringify(model, null, 2),
    rev: current.result.revision,
  });
  assert.equal(written.error, undefined, JSON.stringify(written.error));
  return path;
}

function v2Model(name, links = []) {
  return {
    version: 2,
    name,
    tick_ms: 1,
    platform: { kind: 'host', profile: 'host_default' },
    components: [
      { id: 'm', type: 'module', source_dir: 'src' },
      { id: 'tick', type: 'task.tick', parent: 'm' },
    ],
    links,
  };
}

async function openProject(page, path) {
  await page.goto(base);
  await page.fill('[data-id="project-path"]', path);
  await page.click('[data-id="open"]');
  await page.waitForSelector('[data-id="editor"]');
}

before(async () => {
  server = await createServer({
    configFile: false,
    root: process.cwd(),
    logLevel: 'silent',
    plugins: [react(), efwBridge()],
    server: { host: '127.0.0.1', middlewareMode: false, port: 0, strictPort: false, watch: null, hmr: false },
  });
  await server.listen();
  base = `http://127.0.0.1:${server.httpServer.address().port}`;
  browser = await chromium.launch({ headless: true });
});

after(async () => {
  if (browser) await browser.close();
  if (server) await server.close();
  rmSync(work, { recursive: true, force: true });
});

test('v2 执行计划 → 生成预览/提交', async () => {
  const path = await createProject('ui_v2_gen', v2Model('ui_v2_gen'));
  const page = await browser.newPage();
  page.setDefaultTimeout(60000);
  await openProject(page, path);

  await page.waitForSelector('[data-id="v2-plan-panel"]', { timeout: 60000 });
  assert.match(await page.locator('[data-id="v2-check-state"]').textContent(), /未检查/);
  await page.click('[data-id="act-tools"]');
  await page.click('[data-id="v2-check"]');
  await page.waitForFunction(() => document.querySelector('[data-id="v2-stats"]')?.textContent?.includes('tasks 1'));
  assert.equal(await page.locator('[data-id="migration-panel"]').count(), 0, '迁移面板应已删除');

  await page.click('[data-id="v2-preview"]');
  await page.waitForSelector('[data-id="v2-files"]');
  assert.ok((await page.locator('[data-id="v2-files"]').textContent()).includes('generated/efw_app.c'));
  await page.click('[data-id="v2-commit"]');
  await page.waitForSelector('[data-id="v2-committed"]');
  await page.click('[data-id="act-explorer"]');
  await page.waitForSelector('[data-id="file-generated/efw_app.c"]');
  await page.close();
});

test('component_binding_demo：直接进入 v2 画布', async () => {
  const path = join(work, 'component_demo');
  cpSync('examples/component_binding_demo', path, {
    recursive: true,
    filter: (source) => !/(?:^|[\\/])(?:generated|build|\.efw)(?:[\\/]|$)/.test(source),
  });
  const page = await browser.newPage();
  page.setDefaultTimeout(60000);
  await openProject(page, path);
  await page.waitForSelector('[data-id="v2-plan-panel"]');
  await page.waitForSelector('[data-id="v2-node-root_module"]');
  assert.match(await page.locator('[data-id="v2-check-state"]').textContent(), /未检查/);
  await page.click('[data-id="act-tools"]');
  await page.click('[data-id="v2-check"]');
  await page.waitForFunction(() => document.querySelector('[data-id="v2-stats"]')?.textContent?.includes('tasks 1'));
  assert.equal(await page.locator('[data-id="migration-panel"]').count(), 0, '不应显示迁移面板');

  // 初始化顺序来自计划，不是画布布局：sensor1 → processor1 → actuator1。
  const initOrder = await page.locator('[data-id="v2-init-order"]').textContent();
  assert.match(initOrder, /root_module/);
  const positions = ['sensor1', 'processor1', 'actuator1'].map((id) => initOrder.indexOf(id));
  assert.ok(positions.every((position) => position >= 0), `初始化顺序缺少节点：${initOrder}`);
  assert.deepEqual([...positions].sort((a, b) => a - b), positions, `绑定顺序应按依赖拓扑：${initOrder}`);

  // 任务周期来自计划 tasks[].config；fixture 的 tick 默认 10ms。
  const periods = await page.locator('[data-id="v2-task-periods"]').textContent();
  assert.match(periods, /每 10 ms/);
  await page.close();
});

test('组件工坊：保存工程适配器后可在蓝图组件库中添加', async () => {
  const path = await createProject('ui_v2_workshop', v2Model('ui_v2_workshop'));
  const page = await browser.newPage();
  page.setDefaultTimeout(60000);
  await openProject(page, path);
  await page.waitForSelector('[data-id="v2-plan-panel"]');

  await page.click('[data-id="act-components"]');
  await page.waitForSelector('[data-id="component-workshop"]');
  await page.click('[data-id="component-new-adapter"]');
  await page.fill('[data-id="component-id"]', 'project.demo_sensor');
  await page.fill('[data-id="component-label"]', '工程传感器');
  await page.fill('[data-id="component-description"]', '读取演示温度。');
  await page.getByLabel('添加输入端口').click();
  await page.fill('[data-id="输入端口-name-0"]', 'trigger');
  await page.getByLabel('添加输出端口').click();
  await page.fill('[data-id="输出端口-name-0"]', 'value');
  await page.click('[data-id="component-save"]');
  await page.waitForFunction(() => document.querySelector('[data-id="component-notice"]')?.textContent?.includes('已保存'));
  assert.match(await page.locator('[data-id="component-workshop"]').textContent(), /工程传感器/);

  await page.click('[data-id="act-blueprint"]');
  await page.click('[data-id="v2-enter-m"]');
  await page.waitForSelector('[data-id="v2-add-project.demo_sensor"]');
  assert.match(await page.locator('[data-id="v2-add-project.demo_sensor"]').getAttribute('title'), /读取演示温度/);
  await page.click('[data-id="v2-add-project.demo_sensor"]');
  await page.waitForSelector('[data-id="v2-node-project_demo_sensor"]');
  await page.waitForFunction(() => document.querySelector('[data-id="v2-inspector"]')?.textContent?.includes('读取演示温度'));

  // 绑定区直接编写一个函数：默认写入当前模块的源码目录。
  await page.click('[data-id="v2-new-function-run"]');
  await page.waitForSelector('[data-id="v2-function-creator-run"]');
  await page.fill('[data-id="v2-function-name"]', 'DemoSensor_Run');
  await page.click('[data-id="v2-function-create"]');
  await page.waitForFunction(() => document.querySelector('[data-id="v2-function-created"]')?.textContent?.includes('DemoSensor_Run'));
  const written = readFileSync(join(path, 'src', 'project_demo_sensor.c'), 'utf8');
  assert.match(written, /float DemoSensor_Run\(float trigger\)/);
  assert.match(written, /@efw\.function type=project\.demo_sensor/);
  const filter = await page.locator('[data-id="v2-binding-file-filter"]').textContent();
  assert.match(filter, /src\/project_demo_sensor\.c|模块内全部文件/);
  await page.close();
});

test('组件工坊：结构化 project_c 入口编辑保持参数和返回值', async () => {
  const path = await createProject('ui_v2_structured_component', v2Model('ui_v2_structured_component'));
  const page = await browser.newPage();
  page.setDefaultTimeout(60000);
  await openProject(page, path);
  await page.waitForSelector('[data-id="v2-plan-panel"]');

  await page.click('[data-id="act-components"]');
  await page.waitForSelector('[data-id="component-workshop"]');
  await page.click('[data-id="component-new-adapter"]');
  await page.fill('[data-id="component-id"]', 'project.structured_sensor');
  await page.fill('[data-id="component-label"]', '结构化传感器');
  await page.locator('[data-id="component-editor"] input[type="checkbox"]').first().check();
  await page.getByLabel('添加输入端口').click();
  await page.fill('[data-id="输入端口-name-0"]', 'trigger');
  await page.getByLabel('添加输出端口').click();
  await page.fill('[data-id="输出端口-name-0"]', 'feedback');
  await page.click('[data-id="component-add-arg-run"]');
  await page.getByLabel('run 参数 0 来源').selectOption('port:trigger');
  await page.getByLabel('run 返回方式').selectOption('value');
  await page.getByLabel('run 返回端口').selectOption('feedback');
  await page.fill('[data-id="component-entrypoint-function-run"]', 'sensor_run');
  await page.click('[data-id="component-save"]');
  await page.waitForFunction(() => document.querySelector('[data-id="component-notice"]')?.textContent?.includes('已保存'));

  const componentPath = join(path, '.efw', 'components', 'project.structured_sensor.json');
  let saved = JSON.parse(readFileSync(componentPath, 'utf8'));
  assert.deepEqual(saved.execution.entrypoints.run.args, [
    { param: 0, source: { kind: 'port', name: 'trigger' } },
  ]);
  assert.deepEqual(saved.execution.entrypoints.run.returns, { kind: 'value', port: 'feedback' });

  // 只改函数名，结构化参数和返回契约必须保留；移除可选入口后不应留下空 key。
  await page.fill('[data-id="component-entrypoint-function-run"]', 'sensor_run_v2');
  await page.getByRole('button', { name: '启用 init' }).click();
  await page.fill('[data-id="component-entrypoint-function-init"]', 'sensor_init');
  await page.getByRole('button', { name: '移除 init 入口' }).click();
  await page.click('[data-id="component-save"]');
  await page.waitForFunction(() => document.querySelector('[data-id="component-notice"]')?.textContent?.includes('已保存'));

  saved = JSON.parse(readFileSync(componentPath, 'utf8'));
  assert.equal(saved.execution.entrypoints.run.function, 'sensor_run_v2');
  assert.deepEqual(saved.execution.entrypoints.run.args, [
    { param: 0, source: { kind: 'port', name: 'trigger' } },
  ]);
  assert.deepEqual(saved.execution.entrypoints.run.returns, { kind: 'value', port: 'feedback' });
  assert.equal(Object.hasOwn(saved.execution.entrypoints, 'init'), false);
  await page.close();
});


  const bad = v2Model('ui_v2_bad', [
    { id: 'bad_link', kind: 'connection', channel: 'event', from: { node: 'ghost', port: 'run' }, to: { node: 'tick', port: 'run' } },
  ]);
  const path = await createProject('ui_v2_bad', bad);
  writeFileSync(join(path, 'layout.json'), '{oops', 'utf8');
  const page = await browser.newPage();
  page.setDefaultTimeout(60000);
  const methods = [];
  page.on('request', (request) => {
    if (!request.url().endsWith('/rpc') || request.method() !== 'POST') return;
    try { methods.push(JSON.parse(request.postData() ?? '{}').method); } catch { /* 忽略非 JSON */ }
  });
  await openProject(page, path);
  await page.waitForSelector('[data-id="v2-plan-panel"]');
  assert.ok(!methods.includes('blueprint.check'), `打开工程不应自动检查：${methods.join(',')}`);
  assert.ok(!methods.includes('build.run'), `打开工程不应自动构建：${methods.join(',')}`);
  await page.click('[data-id="act-tools"]');
  await page.waitForSelector('[data-id="v2-layout-warning"]');
  assert.ok((await page.locator('[data-id="v2-layout-warning"]').getAttribute('title')).includes('LAYOUT_INVALID'));
  await page.click('[data-id="v2-check"]');
  await page.waitForFunction(() => {
    const text = document.querySelector('[data-id="v2-message"]')?.textContent ?? '';
    return text.includes('检查未通过') || text.includes('没有');
  });
  assert.equal(methods.filter((method) => method === 'blueprint.check').length, 1);
  assert.ok(!methods.includes('project.analyze'), `不应调用 project.analyze：${methods.join(',')}`);
  assert.ok(!methods.includes('generate.preview'), `不应调用 legacy generate.preview：${methods.join(',')}`);
  assert.ok(!methods.includes('generate.commit'), `不应调用 legacy generate.commit：${methods.join(',')}`);
  await page.close();
});
