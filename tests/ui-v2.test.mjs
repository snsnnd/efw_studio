// v2 Studio e2e：v1 迁移入口、迁移后 v2 计划/生成、v2 失败不触发 legacy。
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { mkdtempSync, rmSync, cpSync, writeFileSync } from 'node:fs';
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

function v1Model() {
  return {
    version: 1,
    name: 'v1_flow',
    tick_ms: 1,
    platform: { kind: 'host' },
    components: [
      { id: 'm', type: 'module', source_dir: 'src' },
      { id: 'tick', type: 'task.tick', parent: 'm', props: { period_ms: 10 } },
    ],
    links: [],
  };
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

test('v1 迁移面板 → 提交 → v2 执行计划 → 生成预览/提交', async () => {
  const path = await createProject('ui_v1', v1Model());
  const page = await browser.newPage();
  page.setDefaultTimeout(60000);
  await openProject(page, path);

  await page.click('[data-id="migrate-open"]');
  await page.waitForSelector('[data-id="migration-panel"]');
  await page.click('[data-id="migrate-preview"]');
  await page.waitForFunction(() => document.querySelector('[data-id="migrate-message"]')?.textContent?.includes('预检通过'));
  await page.click('[data-id="migrate-commit"]');
  await page.waitForSelector('[data-id="v2-plan-panel"]', { timeout: 60000 });
  await page.waitForFunction(() => document.querySelector('[data-id="v2-stats"]')?.textContent?.includes('tasks 1'));

  await page.click('[data-id="v2-preview"]');
  await page.waitForSelector('[data-id="v2-files"]');
  assert.ok((await page.locator('[data-id="v2-files"]').textContent()).includes('generated/efw_app.c'));
  await page.click('[data-id="v2-commit"]');
  await page.waitForSelector('[data-id="v2-committed"]');
  await page.waitForSelector('[data-id="file-generated/efw_app.c"]');
  await page.close();
});

test('component_binding_demo 副本：填 context 后迁移并进入 v2', async () => {
  const path = join(work, 'component_demo');
  cpSync('examples/component_binding_demo', path, {
    recursive: true,
    filter: (source) => !/(?:^|[\\/])(?:generated|build|\.efw)(?:[\\/]|$)/.test(source),
  });
  const page = await browser.newPage();
  page.setDefaultTimeout(60000);
  await openProject(page, path);
  await page.click('[data-id="migrate-open"]');
  await page.waitForSelector('[data-id="migration-panel"]');
  await page.fill('[data-id="migrate-context-type"]', 'SensorContext');
  await page.fill('[data-id="migrate-context-header"]', 'src/components.h');
  await page.click('[data-id="migrate-preview"]');
  await page.waitForFunction(() => document.querySelector('[data-id="migrate-message"]')?.textContent?.includes('预检通过'));
  await page.click('[data-id="migrate-commit"]');
  await page.waitForSelector('[data-id="v2-plan-panel"]', { timeout: 60000 });
  await page.waitForFunction(() => document.querySelector('[data-id="v2-stats"]')?.textContent?.includes('tasks 1'));
  await page.close();
});

test('v2 检查失败时不调用 legacy analyze/generate', async () => {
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
  await page.waitForSelector('[data-id="v2-layout-warning"]');
  assert.ok((await page.locator('[data-id="v2-layout-warning"]').textContent()).includes('LAYOUT_INVALID'));
  await page.waitForFunction(() => {
    const text = document.querySelector('[data-id="v2-message"]')?.textContent ?? '';
    return text.includes('检查未通过') || text.includes('没有');
  });
  assert.ok(!methods.includes('project.analyze'), `不应调用 project.analyze：${methods.join(',')}`);
  assert.ok(!methods.includes('generate.preview'), `不应调用 legacy generate.preview：${methods.join(',')}`);
  assert.ok(!methods.includes('generate.commit'), `不应调用 legacy generate.commit：${methods.join(',')}`);
  await page.close();
});
