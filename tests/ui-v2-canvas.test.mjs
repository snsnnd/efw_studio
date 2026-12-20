// v2 画布 e2e：layout 坐标渲染、节点拖动持久化、非法连线不落盘、合法连线落盘。
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'vite';
import react from '@vitejs/plugin-react';
import { chromium } from 'playwright';
import { efwBridge } from '../tools/bridge.mjs';

const work = mkdtempSync(join(tmpdir(), 'efw-ui-v2-canvas-'));
let server = null;
let base = '';
let browser = null;
let projectPath = '';

const MODEL = {
  version: 2,
  name: 'ui_canvas',
  tick_ms: 1,
  platform: { kind: 'host', profile: 'host_default' },
  components: [
    { id: 'm', type: 'module', source_dir: 'src' },
    { id: 'tick', type: 'task.tick', parent: 'm' },
    {
      id: 'src',
      type: 'sensor.custom',
      parent: 'm',
      ports: { inputs: [], outputs: [{ name: 'value', value_type: 'f32' }] },
      bindings: {
        init: { function: 'init_src', args: [], returns: { kind: 'void' } },
        run: { function: 'read_src', args: [], returns: { kind: 'value', port: 'value' } },
      },
    },
    { id: 'pub', type: 'event.publisher', parent: 'm', props: { topic_ref: 'bus' } },
    { id: 'bus', type: 'event.topic', props: { name: 'bus', mode: 'latest', payload_type: 'void' } },
  ],
  links: [
    {
      id: 'route_pub',
      kind: 'connection',
      channel: 'event',
      from: { node: 'm', port: 'publish_pub' },
      to: { node: 'bus', port: 'pub' },
    },
    {
      id: 'tick_pub',
      kind: 'connection',
      channel: 'event',
      from: { node: 'tick', port: 'tick' },
      to: { node: 'pub', port: 'run' },
    },
  ],
};

const LAYOUT = {
  version: 1,
  nodes: {
    m: { x: 80, y: 360 },
    bus: { x: 420, y: 360 },
    tick: { x: 80, y: 120 },
    src: { x: 80, y: 280 },
    pub: { x: 420, y: 120 },
  },
  views: {},
};

async function rpc(method, params) {
  const response = await fetch(`${base}/rpc`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ method, params }),
  });
  return response.json();
}

async function waitFor(check, timeout = 30000) {
  const started = Date.now();
  for (;;) {
    const value = await check();
    if (value) return value;
    if (Date.now() - started > timeout) throw new Error('等待条件超时');
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
}

function json(name) {
  return JSON.parse(readFileSync(join(projectPath, name), 'utf8'));
}

function layoutViews() {
  try { return json('layout.json').views ?? {}; } catch { return {}; }
}

async function openProject(page) {
  await page.goto(base);
  await page.fill('[data-id="project-path"]', projectPath);
  await page.click('[data-id="open"]');
  await page.waitForSelector('[data-id="editor"]');
  await page.waitForSelector('[data-id="v2-canvas"]');
}

async function enterModule(page) {
  if (await page.locator('[data-id="v2-node-tick"]').count()) return;
  await page.locator('[data-id="v2-fit"]').click();
  await page.locator('[data-id="v2-node-m"]').dblclick();
  await page.waitForSelector('[data-id="v2-node-tick"]');
  await page.locator('[data-id="v2-fit"]').click();
  await waitFor(() => layoutViews()?.m);
}

async function dragPorts(page, from, to) {
  const source = await page.locator(`[data-v2-port="${from}"]`).boundingBox();
  const target = await page.locator(`[data-v2-port="${to}"]`).boundingBox();
  assert.ok(source && target);
  await page.mouse.move(source.x + source.width / 2, source.y + source.height / 2);
  await page.mouse.down();
  await page.mouse.move(target.x + target.width / 2, target.y + target.height / 2, { steps: 8 });
  await page.mouse.up();
}

async function doubleClickPorts(page, from, to) {
  await page.locator(`[data-v2-port="${from}"]`).dblclick();
  await page.waitForSelector('[data-id="v2-link-pending"]');
  await page.locator(`[data-v2-port="${to}"]`).dblclick();
  await page.waitForSelector('[data-id="v2-link-pending"]', { state: 'detached' });
}

async function waitForIdle(page) {
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-id="v2-save-state"]');
    return !!el && !/保存中|待保存/.test(el.textContent);
  });
  await new Promise((resolve) => setTimeout(resolve, 200));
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

  projectPath = join(work, 'ui_canvas');
  const created = await rpc('project.create', { path: projectPath, name: 'ui_canvas' });
  assert.equal(created.error, undefined, JSON.stringify(created.error));
  const current = await rpc('file.read', { path: projectPath, name: 'efw.json' });
  const written = await rpc('file.write', {
    path: projectPath,
    name: 'efw.json',
    content: JSON.stringify(MODEL, null, 2),
    rev: current.result.revision,
  });
  assert.equal(written.error, undefined, JSON.stringify(written.error));
  writeFileSync(join(projectPath, 'layout.json'), JSON.stringify(LAYOUT, null, 2), 'utf8');
  const source = await rpc('file.write', { path: projectPath, name: 'src/view.c', content: 'int view_value = 1;\n', rev: '' });
  assert.equal(source.error, undefined, JSON.stringify(source.error));

  browser = await chromium.launch({ headless: true });
});

after(async () => {
  if (browser) await browser.close();
  if (server) await server.close();
  rmSync(work, { recursive: true, force: true });
});

test('v2 画布：导航、拖动、连线校验与落盘', async (t) => {
  const page = await browser.newPage();
  page.setDefaultTimeout(60000);
  const methods = [];
  page.on('request', (request) => {
    if (request.url().endsWith('/rpc')) methods.push(request.postDataJSON()?.method);
  });
  await openProject(page);
  await page.waitForSelector('[data-v2-port="out|m|publish_pub|event"]');
  assert.equal(methods.includes('blueprint.check'), false);
  assert.equal(methods.includes('build.run'), false);

  await t.test('按 layout 渲染并可进入/返回模块', async () => {
    assert.ok(await page.locator('[data-id="v2-node-m"]').isVisible());
    assert.ok(await page.locator('[data-id="v2-node-bus"]').isVisible());
    assert.equal(await page.locator('[data-id="v2-node-tick"]').count(), 0);
    await enterModule(page);
    assert.ok(await page.locator('[data-id="v2-node-pub"]').isVisible());
    assert.equal(
      await page.locator('[data-id="v2-canvas"]').evaluate((element) => getComputedStyle(element).userSelect),
      'none',
      '画布拖动和双击不应选中文字',
    );
    const portTitle = await page.locator('[data-v2-port="in|src|run|event"] title').textContent();
    assert.match(portTitle, /触发一次采样函数/);
    await page.locator('.bp-crumb', { hasText: '主蓝图' }).click();
    await page.waitForSelector('[data-id="v2-node-bus"]');
  });

  await t.test('显示名称只用于 Studio，画布显示中文名称', async () => {
    await enterModule(page);
    await page.locator('[data-id="v2-node-src"]').click();
    const label = page.locator('.bp-props input[aria-label="显示名称"]');
    await label.waitFor();
    await label.fill('进料传感器');
    await label.blur();
    await waitFor(() => json('efw.json').components.find((item) => item.id === 'src')?.label === '进料传感器');
    assert.match(await page.locator('[data-id="v2-node-src"] .bp-node-title').textContent(), /进料传感器/);
  });

  await t.test('拖动节点只写 layout，不改变模型语义', async () => {
    await enterModule(page);
    const before = json('layout.json').nodes.tick;
    const box = await page.locator('[data-id="v2-node-tick"]').boundingBox();
    assert.ok(box);
    await page.mouse.move(box.x + 50, box.y + box.height / 2);
    await page.mouse.down();
    await new Promise((resolve) => setTimeout(resolve, 120));
    await page.mouse.move(box.x + 110, box.y + box.height / 2 + 40, { steps: 10 });
    await page.mouse.up();

    const moved = await waitFor(() => {
      const node = json('layout.json').nodes.tick;
      return node.x !== before.x || node.y !== before.y ? node : null;
    });
    assert.notDeepEqual({ x: moved.x, y: moved.y }, before);
    assert.equal(json('efw.json').links.length, 2);
    await waitForIdle(page);

    const canvas = await page.locator('[data-id="v2-canvas"]').boundingBox();
    assert.ok(canvas);
    const beforeView = JSON.stringify(layoutViews()?.m);
    await page.mouse.move(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2);
    await page.mouse.wheel(0, -120);
    await waitFor(() => layoutViews()?.m && JSON.stringify(layoutViews().m) !== beforeView);
  });

  await t.test('绑定编辑通过 blueprint.save 落盘', async () => {
    await waitForIdle(page);
    await page.locator('[data-id="v2-node-src"]').click();
    await page.waitForSelector('[data-id="v2-binding-editor"]');
    await page.locator('select[aria-label="init 函数"]').selectOption('');
    await waitFor(() => {
      const component = json('efw.json').components.find((item) => item.id === 'src');
      return component && !component.bindings?.init;
    });
  });

  await t.test('非法连线只提示诊断，不写 efw.json', async () => {
    await waitForIdle(page);
    const before = readFileSync(join(projectPath, 'efw.json'), 'utf8');
    await dragPorts(page, 'out|tick|tick|event', 'in|pub|run|event');
    await page.waitForFunction(() => (
      document.querySelector('[data-id="v2-canvas-message"]')?.textContent?.includes('EFW0302')
    ));
    const text = await page.locator('[data-id="v2-canvas-message"]').textContent();
    assert.ok(text.includes('EFW0302'), text);
    await new Promise((resolve) => setTimeout(resolve, 800));
    assert.equal(readFileSync(join(projectPath, 'efw.json'), 'utf8'), before);
  });

  await t.test('删除连线后，合法连线经 connection.check 写入 efw.json', async () => {
    await waitForIdle(page);
    if (await page.locator('[data-id="v2-node-tick"]').count() === 0) await enterModule(page);
    await page.locator('[data-id="v2-edge-tick_pub"]').click();
    await page.keyboard.press('Delete');
    await waitFor(() => json('efw.json').links.length === 1);
    await waitForIdle(page);

    await page.locator('[data-v2-port="out|tick|tick|event"]').dblclick();
    await page.waitForSelector('[data-id="v2-link-pending"]');
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-id="v2-link-pending"]', { state: 'detached' });
    assert.equal(json('efw.json').links.length, 1, 'Esc 应取消待连线');

    await doubleClickPorts(page, 'out|tick|tick|event', 'in|pub|run|event');
    const saved = await waitFor(() => {
      const links = json('efw.json').links;
      return links.length >= 2 ? links : null;
    });
    assert.ok(saved.some((link) => link.from.node === 'tick' && link.to.node === 'pub'));
  });

  await t.test('新增节点、删除节点与撤销', async () => {
    await waitForIdle(page);
    if (await page.locator('[data-id="v2-node-tick"]').count() === 0) await enterModule(page);
    await page.locator('[data-id="v2-open-library"]').click();
    assert.match(await page.locator('[data-id="v2-add-logic.if"]').getAttribute('title'), /根据布尔条件/);
    await page.locator('[data-id="v2-add-logic.if"]').click();
    await page.waitForSelector('[data-id="v2-node-logic_if"]');
    await waitFor(() => json('efw.json').components.some((item) => item.id === 'logic_if'));
    assert.ok(await waitFor(() => json('layout.json').nodes.logic_if), '新增节点必须有布局坐标');
    await waitForIdle(page);

    await page.locator('[data-id="v2-fit"]').click();
    await page.locator('[data-id="v2-node-logic_if"]').click();
    await page.locator('[data-id="v2-del-node"]').click();
    await waitFor(() => !json('efw.json').components.some((item) => item.id === 'logic_if'));
    await waitForIdle(page);

    await page.locator('[data-id="v2-undo"]').click();
    await page.waitForSelector('[data-id="v2-node-logic_if"]');
    await waitFor(() => json('efw.json').components.some((item) => item.id === 'logic_if'));
  });

  assert.equal(methods.includes('blueprint.check'), false, 'editing, moving, linking and wheel gestures must not run full checks');
  assert.equal(methods.includes('build.run'), false, 'editing must not build');
  await waitForIdle(page);
  await page.close();
});

test('组件库包含注册表扩展组件，并可在模块内新增', async () => {
  const page = await browser.newPage();
  page.setDefaultTimeout(60000);
  await openProject(page);
  await enterModule(page);
  await page.locator('[data-id="v2-open-library"]').click();
  const gpio = page.locator('[data-id="v2-add-hal.gpio_in"]');
  await gpio.waitFor();
  assert.equal(await gpio.isDisabled(), false, '模块内的 GPIO 输入应可新增');
  await gpio.click();
  await page.waitForSelector('[data-id="v2-node-hal_gpio_in"]');
  await waitFor(() => json('efw.json').components.some((item) => item.type === 'hal.gpio_in'));

  const pid = page.locator('[data-id="v2-add-control.pid"]');
  await pid.waitFor();
  assert.equal(await pid.isDisabled(), false, '模块内的 PID 算法应可新增');
  await pid.click();
  await page.waitForSelector('[data-id="v2-node-control_pid"]');
  await waitFor(() => json('efw.json').components.some((item) => item.type === 'control.pid'));
  assert.equal(await page.locator('[data-id="v2-binding-editor"]').count(), 0,
    '算法节点由 EFW 核心实现，不绑定用户 init/run/stop 函数');
  const antiWindup = page.locator('.bp-props input[type="checkbox"][aria-label="抗积分饱和"]');
  await antiWindup.waitFor();
  await antiWindup.check();
  await waitFor(() => json('efw.json').components
    .find((item) => item.type === 'control.pid')?.props?.anti_windup === true);
  await waitForIdle(page);
  await page.close();
});

for (const mode of ['saved', 'delayed', 'failed']) {
  test(`蓝图会话跨源码视图保留草稿与历史：${mode}`, async () => {
    writeFileSync(join(projectPath, 'efw.json'), JSON.stringify(MODEL, null, 2), 'utf8');
    writeFileSync(join(projectPath, 'layout.json'), JSON.stringify(LAYOUT, null, 2), 'utf8');
    const page = await browser.newPage();
    page.setDefaultTimeout(60000);
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    let checks = 0;
    let failSave = mode === 'failed';
    let release;
    let started;
    const gate = new Promise((resolve) => { release = resolve; });
    const saveStarted = new Promise((resolve) => { started = resolve; });
    await page.route('**/rpc', async (route) => {
      const payload = route.request().postDataJSON();
      if (payload.method === 'blueprint.check') checks += 1;
      if (payload.method === 'blueprint.save') {
        started();
        if (failSave) {
          await route.fulfill({ json: { error: { code: 'CONFLICT', message: 'simulated save conflict' } } });
          return;
        }
        if (mode === 'delayed') await gate;
      }
      await route.continue();
    });
    try {
      await openProject(page);
      await page.waitForSelector('[data-v2-port="out|m|publish_pub|event"]');
      assert.equal(checks, 0, 'opening the canvas only resolves editor metadata');
      await page.locator('[data-id="v2-open-library"]').click();
      await page.locator('[data-id="v2-add-event.topic"]').click();
      await saveStarted;
      await page.waitForSelector('[data-id="v2-node-event_topic"]');
      if (mode !== 'delayed') await waitForIdle(page);
      const beforeSwitch = checks;
      await page.locator('[data-id="act-explorer"]').click();
      await page.locator('[data-id="file-src/view.c"]').click();
      await page.waitForSelector('.monaco-editor');
      assert.equal(await page.locator('[data-id="v2-canvas-root"]').count(), 0);
      release();
      if (mode === 'delayed') {
        await waitFor(() => json('efw.json').components.some((item) => item.id === 'event_topic'));
        await page.locator('[data-id="tab-problems"]').click();
        assert.equal(await page.locator('[data-id="problems-body"]').count(), 1);
      }
      await page.locator('[data-id="tab-blueprint"]').click();
      await page.waitForSelector('[data-id="v2-node-event_topic"]');
      await waitForIdle(page);
      assert.equal(checks, beforeSwitch, 'view remount must not check disk or replace workflow results');
      assert.equal(await page.locator('[data-id="v2-undo"]').isEnabled(), true);
      if (mode === 'failed') {
        assert.match(await page.locator('[data-id="v2-save-state"]').textContent(), /未保存/);
        assert.match(await page.locator('[data-id="v2-canvas-message"]').textContent(), /simulated save conflict/);
        assert.equal(json('efw.json').components.some((item) => item.id === 'event_topic'), false);
        await page.locator('[data-id="act-tools"]').click();
        assert.equal(await page.locator('[data-id="v2-preview"]').isDisabled(), true);
        assert.equal(await page.locator('[data-id="v2-commit"]').isDisabled(), true);
        failSave = false;
        await page.locator('[data-id="v2-retry-save"]').click();
        await waitFor(() => json('efw.json').components.some((item) => item.id === 'event_topic'));
        await waitForIdle(page);
        assert.equal(await page.locator('[data-id="v2-retry-save"]').count(), 0);
      }
      await page.locator('[data-id="v2-undo"]').click();
      await waitFor(() => !json('efw.json').components.some((item) => item.id === 'event_topic'));
      await waitForIdle(page);
      await page.locator('[data-id="v2-redo"]').click();
      await waitFor(() => json('efw.json').components.some((item) => item.id === 'event_topic'));
      await waitForIdle(page);
      assert.deepEqual(errors, []);
    } finally {
      release();
      await page.close();
    }
  });
}

test('源码冲突可保留或载入，延迟载入不覆盖新编辑', async () => {
  writeFileSync(join(projectPath, 'src/view.c'), 'int disk_original;\n', 'utf8');
  const page = await browser.newPage();
  page.setDefaultTimeout(60000);
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const edit = async (text) => {
    await page.locator('.monaco-editor textarea').focus();
    await page.keyboard.press('Control+a');
    await page.keyboard.insertText(text);
  };
  const saveConflict = async () => {
    await page.keyboard.press('Control+s');
    await page.waitForSelector('[data-id="source-conflict"]');
  };
  try {
    await openProject(page);
    await page.locator('[data-id="act-explorer"]').click();
    await page.locator('[data-id="file-src/view.c"]').click();
    await page.waitForSelector('.monaco-editor');
    await edit('int local_draft;\n');
    writeFileSync(join(projectPath, 'src/view.c'), 'int disk_changed;\n', 'utf8');
    await saveConflict();
    assert.match(await page.locator('.monaco-editor .view-lines').textContent(), /local_draft/);
    await page.locator('[data-id="source-conflict-dismiss"]').click();
    assert.equal(await page.locator('[data-id="source-conflict"]').count(), 0);
    assert.equal(await page.locator('.dirty-dot').count(), 1);
    await page.locator('.monaco-editor textarea').focus();
    await saveConflict();
    await page.locator('[data-id="source-conflict-reload"]').click();
    await page.waitForFunction(() => !document.querySelector('[data-id="source-conflict"]'));
    assert.match(await page.locator('.monaco-editor .view-lines').textContent(), /disk_changed/);
    assert.equal(await page.locator('.dirty-dot').count(), 0);

    await edit('int local_again;\n');
    writeFileSync(join(projectPath, 'src/view.c'), 'int disk_newer;\n', 'utf8');
    await saveConflict();
    let readStarted;
    const started = new Promise((resolve) => { readStarted = resolve; });
    await page.route('**/rpc', async (route) => {
      const payload = route.request().postDataJSON();
      if (payload.method === 'file.read' && payload.params.name === 'src/view.c') {
        readStarted();
        await gate;
      }
      await route.continue();
    });
    await page.locator('[data-id="source-conflict-reload"]').click();
    await started;
    await edit('int newest_local_edit;\n');
    const response = page.waitForResponse((res) => res.url().endsWith('/rpc') && res.request().postDataJSON()?.method === 'file.read');
    release();
    await (await response).finished();
    assert.match(await page.locator('.monaco-editor .view-lines').textContent(), /newest_local_edit/);
    assert.equal(await page.locator('.dirty-dot').count(), 1);
    assert.equal(await page.locator('[data-id="source-conflict"]').count(), 1);
    const geometry = await page.evaluate(() => {
      const banner = document.querySelector('[data-id="source-conflict"]').getBoundingClientRect();
      const editor = document.querySelector('.monaco-editor').getBoundingClientRect();
      const view = document.querySelector('.editor-view').getBoundingClientRect();
      return { bannerBottom: banner.bottom, editorTop: editor.top, editorBottom: editor.bottom, viewBottom: view.bottom };
    });
    assert.ok(geometry.editorTop >= geometry.bannerBottom - 1, 'conflict banner must not cover source text');
    assert.ok(geometry.editorBottom <= geometry.viewBottom + 1, 'source editor must fit below the banner');
    await page.screenshot({ path: join(tmpdir(), 'efw-studio-conflict-preview.png'), fullPage: true });
    await page.locator('[data-id="source-conflict-reload"]').click();
    await page.waitForFunction(() => !document.querySelector('[data-id="source-conflict"]'));
    assert.match(await page.locator('.monaco-editor .view-lines').textContent(), /disk_newer/);
    assert.equal(await page.locator('.dirty-dot').count(), 0);
    assert.deepEqual(errors, []);
  } finally {
    release();
    await page.close();
  }
});
