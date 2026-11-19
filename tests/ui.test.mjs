// node --test：真实浏览器 e2e——拉起 Vite 开发桥 + 无头 Chromium，
// 走 欢迎页 → 打开项目 → 活动栏切换/收起侧栏 → 搜索视图 的完整 UI 链路。
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'vite';
import react from '@vitejs/plugin-react';
import { chromium } from 'playwright';
import { efwBridge } from '../tools/bridge.mjs';

const work = mkdtempSync(join(tmpdir(), 'efw-ui-'));
const projectPath = join(work, 'ui_demo');
let server = null;
let base = '';
let browser = null;
let page = null;

async function rpc(method, params) {
  const response = await fetch(`${base}/rpc`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ method, params }),
  });
  return response.json();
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

  // 建一个带源码的测试项目
  const res = await fetch(`${base}/rpc`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ method: 'project.create', params: { path: projectPath, name: 'ui_demo' } }),
  });
  const created = await res.json();
  assert.equal(created.error, undefined);
   await fetch(`${base}/rpc`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ method: 'file.write', params: { path: projectPath, name: 'src/app.c', content: 'int led_on(int value) {\n    return value;\n}\n', rev: '' } }),
  });
  await fetch(`${base}/rpc`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ method: 'file.write', params: { path: projectPath, name: 'board/io.c', content: 'void board_init(void) {}\n', rev: '' } }),
  });
  await fetch(`${base}/rpc`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
     body: JSON.stringify({ method: 'file.write', params: { path: projectPath, name: 'src/mod1/module.c', content: '/* @efw.function type=sensor.custom label="模块采样" */\nfloat module_read(int value) {\n    return (float)value;\n}\n', rev: '' } }),
  });

  browser = await chromium.launch({ headless: true });
  page = await browser.newPage();
  page.setDefaultTimeout(60000);
  await page.goto(base);
});

after(async () => {
  if (browser) await browser.close();
  if (server) await server.close();
  rmSync(work, { recursive: true, force: true });
});

test('欢迎页 → 打开项目 → 进入编辑器', async () => {
  assert.equal(await page.locator('[data-id="import-stm32"]').count(), 1, '欢迎页应提供 STM32 工程导入入口');
  await page.fill('[data-id="project-path"]', projectPath);
  await page.click('[data-id="open"]');
  await page.waitForSelector('[data-id="editor"]');
  await page.waitForSelector('[data-id="file-src/app.c"]');
  assert.equal(await page.locator('.open-editors').count(), 0, '资源管理器顶部不再显示打开的编辑器区块');
});

test('活动栏：点活动图标收起侧栏，再点展开；图标保持 active（照 VS Code）', async () => {
  const sidebar = page.locator('.sidebar');
  const explorer = page.locator('[data-id="act-explorer"]');
  await assert.ok(await sidebar.isVisible(), '侧栏初始可见');
  assert.ok((await explorer.getAttribute('class')).includes('active'));

  await explorer.click();
  assert.ok(!(await sidebar.isVisible()), '点活动图标后侧栏应收起');

  await explorer.click();
  assert.ok(await sidebar.isVisible(), '再点应重新展开');
});

test('活动栏：切换到搜索视图，再切回资源管理器', async () => {
  const searchBtn = page.locator('[data-id="act-search"]');
  await searchBtn.click();
  await page.waitForSelector('[data-id="search-view"]');
  assert.ok(!(await page.locator('.tree').isVisible()), '搜索视图下不应显示文件树');

  await page.locator('[data-id="act-explorer"]').click();
  await page.waitForSelector('.tree');
  assert.ok(!(await page.locator('[data-id="search-view"]').isVisible()), '资源管理器下不应显示搜索视图');
});

test('Ctrl+B 切换侧栏；搜索结果点击跳转', async () => {
  const sidebar = page.locator('.sidebar');
  await page.keyboard.press('Control+b');
  assert.ok(!(await sidebar.isVisible()), 'Ctrl+B 应收起侧栏');
  await page.keyboard.press('Control+b');
  assert.ok(await sidebar.isVisible(), 'Ctrl+B 应展开侧栏');

  // 搜索 → 结果 → 点击跳转：编辑器打开目标文件
  await page.click('[data-id="act-search"]');
  await page.fill('[data-id="search-view"] input', 'led_on');
  await page.waitForSelector('[data-id="match-src/app.c-1"]');
  await page.click('[data-id="match-src/app.c-1"]');
  await page.waitForSelector('.monaco-editor');
  const activeTab = await page.locator('.tab.active .tname').textContent();
  assert.equal(activeTab, 'app.c');
});

test('蓝图 v2：直接进入执行计划，不再提供迁移入口与 legacy 画布', async () => {
  await page.click('[data-id="tab-blueprint"]');
  await page.waitForSelector('[data-id="v2-plan-panel"]');
  assert.equal(await page.locator('[data-id="migration-panel"]').count(), 0, '迁移面板应已删除');
  assert.equal(await page.locator('[data-id="bp-canvas"]').count(), 0, 'legacy 画布应已删除');
  assert.equal(await page.locator('[data-id="act-blueprint"]').count(), 0, '活动栏不再提供蓝图树入口');
});
