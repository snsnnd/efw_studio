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
  await page.locator('[data-id="v2-node-m"]').dblclick();
  await page.waitForSelector('[data-id="v2-node-tick"]');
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

async function waitForIdle(page) {
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-id="v2-save-state"]');
    return !!el && !el.textContent.includes('保存中');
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
  await openProject(page);

  await t.test('按 layout 渲染并可进入/返回模块', async () => {
    assert.ok(await page.locator('[data-id="v2-node-m"]').isVisible());
    assert.ok(await page.locator('[data-id="v2-node-bus"]').isVisible());
    assert.equal(await page.locator('[data-id="v2-node-tick"]').count(), 0);
    await enterModule(page);
    assert.ok(await page.locator('[data-id="v2-node-pub"]').isVisible());
    await page.locator('.bp-crumb', { hasText: '主蓝图' }).click();
    await page.waitForSelector('[data-id="v2-node-bus"]');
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
    await page.mouse.move(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2);
    await page.mouse.wheel(0, -120);
    await waitFor(() => layoutViews()?.m);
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

    await dragPorts(page, 'out|tick|tick|event', 'in|pub|run|event');
    const saved = await waitFor(() => {
      const links = json('efw.json').links;
      return links.length >= 2 ? links : null;
    });
    assert.ok(saved.some((link) => link.from.node === 'tick' && link.to.node === 'pub'));
  });

  await t.test('新增节点、删除节点与撤销', async () => {
    await waitForIdle(page);
    if (await page.locator('[data-id="v2-node-tick"]').count() === 0) await enterModule(page);
    await page.locator('[data-id="v2-add-type"]').selectOption('logic.if');
    await page.locator('[data-id="v2-add-node"]').click();
    await page.waitForSelector('[data-id="v2-node-logic_if"]');
    await waitFor(() => json('efw.json').components.some((item) => item.id === 'logic_if'));
    assert.ok(await waitFor(() => json('layout.json').nodes.logic_if), '新增节点必须有布局坐标');
    await waitForIdle(page);

    await page.locator('[data-id="v2-node-logic_if"]').click();
    await page.locator('[data-id="v2-del-node"]').click();
    await waitFor(() => !json('efw.json').components.some((item) => item.id === 'logic_if'));
    await waitForIdle(page);

    await page.locator('[data-id="v2-undo"]').click();
    await page.waitForSelector('[data-id="v2-node-logic_if"]');
    await waitFor(() => json('efw.json').components.some((item) => item.id === 'logic_if'));
  });

  await page.close();
});
