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
  await page.waitForSelector('[data-id="blueprint-sidebar"]');
  assert.ok((await page.locator('[data-id="act-blueprint"]').getAttribute('class')).includes('active'));
  assert.equal(await page.locator('[data-id="v2-check-state"]').textContent(), '未检查');
  await page.click('[data-id="act-explorer"]');
  await page.waitForSelector('[data-id="file-src/app.c"]');
  assert.equal(await page.locator('.open-editors').count(), 0, '资源管理器顶部不再显示打开的编辑器区块');
});

test('活动栏：点活动图标收起侧栏，再点展开；图标保持 active（照 VS Code）', async () => {
  const sidebar = page.locator('.sidebar');
  const explorer = page.locator('[data-id="act-explorer"]');
  assert.equal(await page.locator('.activitybar .act').first().getAttribute('data-id'), 'act-blueprint',
    '蓝图组件树图标应位于资源管理器之上');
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

test('菜单方向键导航；Esc 关闭并把焦点还给菜单按钮', async () => {
  const title = page.locator('[data-id="menu-文件"]');
  await title.focus();
  await page.keyboard.press('Enter');
  await page.waitForSelector('[role="menu"]');
  const focusedIsItem = await page.evaluate(() => document.activeElement?.getAttribute('role') === 'menuitem');
  assert.ok(focusedIsItem, '展开菜单后应聚焦第一项');
  await page.keyboard.press('ArrowDown');
  assert.ok(await page.evaluate(() => document.activeElement?.getAttribute('role') === 'menuitem'));
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('[role="menu"]').count(), 0);
  assert.equal(await page.evaluate(() => document.activeElement?.getAttribute('data-id')), 'menu-文件');
});

test('快速打开 Esc 关闭后恢复原焦点', async () => {
  const searchBtn = page.locator('[data-id="act-explorer"]');
  await searchBtn.focus();
  assert.equal(await page.evaluate(() => document.activeElement?.getAttribute('data-id')), 'act-explorer');
  await page.keyboard.press('Control+p');
  await page.waitForSelector('[data-id="quick-open"]');
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('[data-id="quick-open"]').count(), 0);
  await page.waitForFunction(() => document.activeElement?.getAttribute('data-id') === 'act-explorer');
});

test('蓝图 v2：画布与左侧组件树独立于手动检查工具', async () => {
  await page.click('[data-id="tab-blueprint"]');
  await page.waitForSelector('[data-id="v2-plan-panel"]');
  assert.equal(await page.locator('[data-id="migration-panel"]').count(), 0, '迁移面板应已删除');
  assert.equal(await page.locator('[data-id="bp-canvas"]').count(), 0, 'legacy 画布应已删除');
  await page.click('[data-id="act-blueprint"]');
  await page.waitForSelector('[data-id="v2-component-library"]');
  assert.equal(await page.locator('[data-id="v2-check-state"]').textContent(), '未检查');
  assert.equal(await page.locator('[data-id="v2-plan-panel"] [data-id="v2-check"]').count(), 0);
  await page.click('[data-id="act-tools"]');
  await page.waitForSelector('[data-id="blueprint-tools"]');
  assert.equal(await page.locator('[data-id="v2-check-state"]').textContent(), '未检查', '打开工具不自动检查');
  const checked = page.waitForResponse((response) => response.url().endsWith('/rpc')
    && response.request().postDataJSON()?.method === 'blueprint.check');
  await page.click('[data-id="v2-check"]');
  await checked;
  await page.waitForFunction(() => {
    const status = document.querySelector('[data-id="v2-check-state"]')?.textContent;
    return status === '检查通过' || status?.startsWith('检查未通过');
  });
});

test('手动构建先保存源码和等待中的蓝图，不隐式检查或生成', async () => {
  const methods = [];
  const record = (request) => {
    if (request.url().endsWith('/rpc') && request.method() === 'POST') methods.push(request.postDataJSON()?.method);
  };
  const doctor = async (route) => {
    if (route.request().postDataJSON()?.method !== 'build.doctor') return route.continue();
    await route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({ result: {
        ok: true, platform: { kind: 'stm32', backend: 'keil' }, tools: {}, checks: [], diagnostics: [],
      } }),
    });
  };
  page.on('request', record);
  await page.route('**/rpc', doctor);
  try {
    await page.click('[data-id="act-explorer"]');
    await page.click('[data-id="file-src/app.c"]');
    await page.waitForSelector('.monaco-editor');
    await page.locator('.monaco-editor textarea').focus();
    await page.keyboard.press('Control+a');
    await page.keyboard.insertText('int saved_before_build(void) { return 1; }\n');
    await page.clock.install();
    await page.clock.pauseAt(new Date());
    await page.click('[data-id="tab-blueprint"]');
    await page.click('[data-id="act-blueprint"]');
    await page.click('[data-id="v2-add-module"]');
    assert.equal(await page.locator('[data-id="v2-save-state"]').textContent(), '待保存');
    assert.equal(methods.includes('blueprint.save'), false, '未到自动保存时限');
    await page.click('[data-id="act-tools"]');
    await page.click('[data-id="v2-build"]');
    await page.waitForFunction(() => document.querySelector('[data-id="output-body"]')?.textContent.includes('Studio 只做只读预检'));
    assert.ok(methods.indexOf('file.write') >= 0, '源码应已保存');
    assert.ok(methods.indexOf('blueprint.save') > methods.indexOf('file.write'));
    assert.ok(methods.indexOf('build.doctor') > methods.indexOf('blueprint.save'));
    assert.equal(methods.includes('build.run'), false, 'Keil 体检不启动 Host 构建');
    assert.equal(methods.includes('blueprint.check'), false);
    assert.equal(methods.some((method) => method?.startsWith('generate.')), false);
    const source = await rpc('file.read', { path: projectPath, name: 'src/app.c' });
    assert.match(source.result.content, /saved_before_build/);
    assert.equal(await page.locator('[data-id="v2-save-state"]').textContent(), '已保存');
  } finally {
    await page.clock.resume();
    page.off('request', record);
    await page.unroute('**/rpc', doctor);
  }
});
