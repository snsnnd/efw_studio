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
    server: { middlewareMode: false, port: 0, strictPort: false, watch: null, hmr: false },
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

test('运行菜单：生成 generated/ → 资源管理器出现只读组，打开后 Monaco 只读', async () => {
  await page.click('[data-id="menu-运行"]');
  await page.click('[data-id="menu-运行-生成 generated/"]');
  // 输出面板出现生成日志
  await page.click('[data-id="tab-output"]');
  await page.waitForSelector('[data-id="output-body"]', { timeout: 30000 });
  await page.waitForFunction(() => document.querySelector('[data-id="output-body"]')?.textContent?.includes('已生成'), { timeout: 30000 });

  // 生成期间停在搜索视图的话，先切回资源管理器再断言 generated/ 组
  const explorerVisible = await page.locator('.tree').isVisible().catch(() => false);
  if (!explorerVisible) await page.click('[data-id="act-explorer"]');
  await page.waitForSelector('[data-id="file-generated/main.c"]', { timeout: 30000 });
  await page.waitForSelector('[data-id="file-generated/CMakeLists.txt"]');

  const treeRows = await page.locator('.tree .tree-row').evaluateAll((rows) => rows.map((row) => ({
    text: row.querySelector('.name')?.textContent?.trim(), padding: getComputedStyle(row).paddingLeft,
  })));
  const rowPadding = (text) => treeRows.find((row) => row.text === text)?.padding;
  assert.equal(rowPadding('efw.json'), rowPadding('src'), 'efw.json 应与 src 同级对齐');
  assert.equal(rowPadding('src'), rowPadding('board'), 'src 与 board 应同级对齐');
  assert.equal(rowPadding('main.c'), rowPadding('CMakeLists.txt'), '生成的 main.c 与 CMakeLists.txt 应同级对齐');

  await page.click('[data-id="file-generated/main.c"]');
  await page.waitForSelector('.monaco-editor');
  // Monaco 的 readOnly 是内部行为，不渲染 HTML 属性——用行为断言：聚焦打字，内容必须不变
  await page.click('.monaco-editor .view-lines');
  const before = await page.locator('.monaco-editor .view-lines').textContent();
  await page.keyboard.type('XXX');
  await page.waitForTimeout(200);
  const after = await page.locator('.monaco-editor .view-lines').textContent();
  assert.equal(after, before, 'generated/ 文件应为只读（打字不改内容）');
});

test('蓝图：主蓝图 → 模块子蓝图 → 层级保存落盘', async () => {
  await page.click('[data-id="tab-blueprint"]');
  await page.waitForSelector('[data-id="bp-canvas"]');

  // 面板搜索过滤
  await page.fill('.bp-palette-search', 'processor');
  assert.equal(await page.locator('.bp-palette-item').count(), 1);
  await page.fill('.bp-palette-search', '');

  // 主蓝图：加一个业务模块
  await page.click('[data-id="act-blueprint"]');   // 侧栏切到蓝图树
   await page.click('[data-id="palette-module"]');
   await page.waitForSelector('[data-id="bp-node-mod1"]');
   await page.waitForSelector('[data-id="bp-tree-node-mod1"]');   // 树里自动出现
   await page.click('[data-id="act-explorer"]');
   await page.waitForSelector('[data-id="dir-src/mod1"]');
   await page.waitForSelector('[data-id="file-src/mod1/module.c"]');
   await page.click('[data-id="act-blueprint"]');

  // 双击模块卡片 → 进入子蓝图（面包屑切换）
  await page.dblclick('[data-id="bp-node-mod1"]');
  await page.waitForFunction(() => document.querySelector('.bp-crumb.active')?.textContent === '业务模块');

  // 子蓝图里：先创建语义卡片，再在属性面板绑定源码函数
  await page.click('[data-id="palette-sensor.custom"]');
  await page.waitForSelector('[data-id="bp-node-sensor1"]');
  await page.click('[data-id="bp-node-sensor1"]');
  const functionOptions = await page.locator('select[aria-label="读取函数"] option').evaluateAll((options) => options.map((option) => option.value));
  assert.ok(functionOptions.includes('module_read'));
  assert.ok(!functionOptions.includes('led_on'), '模块函数选择器不应显示主蓝图函数');
  await page.selectOption('select[aria-label="读取函数"]', 'module_read');
  await page.waitForSelector('[data-port="sensor1|in|1|value|data"]');
  await page.waitForSelector('.bp-function-summary');

  // 周期任务是执行链起点：tick 触发传感器
  await page.click('[data-id="palette-task.tick"]');
  await page.waitForSelector('[data-id="bp-node-task1"]');
  const taskTick = await page.locator('[data-port="task1|out|0|tick|event"]').boundingBox();
   const sensorTrigger = await page.locator('[data-port="sensor1|in|0|run|event"]').boundingBox();
  assert.match(await page.locator('[data-port="sensor1|in|0|run|event"]').getAttribute('aria-label'), /输入槽位[\s\S]*执行[\s\S]*event[\s\S]*void/);
  await page.mouse.move(taskTick.x + taskTick.width / 2, taskTick.y + taskTick.height / 2);
  await page.mouse.down();
  await page.mouse.move(sensorTrigger.x + sensorTrigger.width / 2, sensorTrigger.y + sensorTrigger.height / 2, { steps: 6 });
  await page.mouse.up();
  await page.waitForSelector('[data-id="bp-edge-0"]', { state: 'attached' });

  // 绑定函数后仍可把语义卡片拖到负坐标区，再加处理器连线
  await page.click('.bp-zoom button[title="重置视图"]');
  const sBox = await page.locator('[data-id="bp-node-sensor1"] .bp-card').boundingBox();
  await page.mouse.move(sBox.x + 60, sBox.y + 12);
  await page.mouse.down();
  for (let y = sBox.y + 12; y > 2; y -= 60) {
    await page.mouse.move(sBox.x + 60, y, { steps: 2 });
    await page.waitForTimeout(60);
  }
  await page.mouse.up();
  const tf = await page.locator('[data-id="bp-node-sensor1"]').getAttribute('transform');
  assert.match(tf ?? '', /translate\(-?\d+ -\d+\)/, `sensor1 应被拖动：${tf}`);
  // 负坐标节点离开当前视口时，从蓝图树重新聚焦，视口应自动居中
  await page.click('[data-id="bp-tree-node-sensor1"]');
  await page.waitForSelector('[data-id="bp-node-sensor1"].is-selected');

  await page.click('[data-id="palette-processor.custom"]');
  await page.waitForSelector('[data-id="bp-node-proc1"]');
   const src = await page.locator('[data-port="sensor1|out|0|value|data"]').boundingBox();
  const dst = await page.locator('[data-port="proc1|in|1|in|data"]').boundingBox();
  await page.mouse.move(src.x + src.width / 2, src.y + src.height / 2);
  await page.mouse.down();
  await page.mouse.move(dst.x + dst.width / 2, dst.y + dst.height / 2, { steps: 6 });
  await page.mouse.up();
  await page.waitForSelector('[data-id="bp-edge-1"]', { state: 'attached' });


  // 模块内部的发布者/订阅者会向上层派生出事件槽位
  await page.click('[data-id="palette-event.publisher"]');
  await page.waitForSelector('[data-id="bp-node-pub1"]');
  await page.click('[data-id="bp-node-pub1"]');
  await page.fill('input[aria-label="话题"]', 'temperature');
  await page.click('[data-id="palette-event.subscriber"]');
  await page.waitForSelector('[data-id="bp-node-sub1"]');
  await page.click('[data-id="bp-node-sub1"]');
  await page.fill('input[aria-label="话题"]', 'temperature');

  // 树：模块可折叠
  await page.click('[data-id="bp-tree-node-mod1"] .twisty');
  assert.equal(await page.locator('[data-id="bp-tree-node-sensor1"]').count(), 0, '折叠后子组件应隐藏');
  await page.click('[data-id="bp-tree-node-mod1"] .twisty');
  await page.waitForSelector('[data-id="bp-tree-node-sensor1"]');

  // 面包屑返回主蓝图
  await page.click('.bp-crumb');
  await page.waitForSelector('[data-id="bp-node-mod1"]');

  // 上层用话题总线连接模块发布槽位与订阅槽位
  await page.click('[data-id="palette-event.topic"]');
  await page.waitForSelector('[data-id="bp-node-topic1"]');
  await page.click('[data-id="bp-node-topic1"]');
  await page.fill('input[aria-label="话题"]', 'temperature');
  await page.waitForSelector('[data-port="mod1|out|0|publish_pub1|event"]');
  await page.waitForSelector('[data-port="mod1|in|0|subscribe_sub1|event"]');
  const connect = async (from, to) => {
    const source = await page.locator(`[data-port="${from}"]`).boundingBox();
    const target = await page.locator(`[data-port="${to}"]`).boundingBox();
    await page.mouse.move(source.x + source.width / 2, source.y + source.height / 2);
    await page.mouse.down();
    await page.waitForTimeout(20);
    await page.mouse.move(target.x + target.width / 2, target.y + target.height / 2, { steps: 6 });
    await page.mouse.up();
  };
  await connect('mod1|out|0|publish_pub1|event', 'topic1|in|0|pub|event');
  await connect('topic1|out|0|sub|event', 'mod1|in|0|subscribe_sub1|event');
  await page.waitForSelector('[data-id="bp-edge-2"]', { state: 'attached' });
  await page.waitForSelector('[data-id="bp-edge-3"]', { state: 'attached' });

  // 树：点击子组件 → 回到模块层并选中；属性面板出现扩充字段
  await page.click('[data-id="bp-tree-node-mod1"]');
  await page.waitForSelector('[data-id="bp-node-sensor1"]');
  await page.click('[data-id="bp-tree-node-sensor1"]');
  await page.waitForFunction(() => document.querySelector('.bp-crumb.active')?.textContent === '业务模块');
  await page.waitForSelector('[data-id="bp-node-sensor1"].is-selected');
  assert.equal(await page.locator('input[aria-label="采样周期"]').count(), 0, '传感器不应重复配置采样周期');
  await page.waitForSelector('input[aria-label="组件 ID"]');
  await page.waitForSelector('input[aria-label="显示名称"]');
  assert.ok(!(await page.locator('.bp-props-head').textContent()).includes('sensor1'), '属性标题不应把组件 ID 当成第二个名称');

  // 保存 → 磁盘校验
  await page.click('[data-id="bp-save"]');
  await page.waitForFunction(() => document.querySelector('[data-id="output-body"]')?.textContent?.includes('已保存 efw.json（蓝图）'), { timeout: 30000 });
  const res = await fetch(`${base}/rpc`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ method: 'file.read', params: { path: projectPath, name: 'efw.json' } }),
  });
   const data = await res.json();
   const model = JSON.parse(data.result.content);
   assert.equal(model.signals, undefined);
   assert.equal(model.flows, undefined);
   assert.equal(model.events, undefined);
   assert.equal(model.machines, undefined);
   assert.equal(model.components.length, 7);
  const module = model.components.find((component) => component.id === 'mod1');
  const sensor = model.components.find((component) => component.id === 'sensor1');
  const publisher = model.components.find((component) => component.id === 'pub1');
  const subscriber = model.components.find((component) => component.id === 'sub1');
  const task = model.components.find((component) => component.id === 'task1');
  const topic = model.components.find((component) => component.id === 'topic1');
  assert.equal(module.type, 'module');
  assert.equal(sensor.parent, 'mod1');
    assert.equal(sensor.props.period_ms, undefined); // 采样周期由目标平台调度
  assert.equal(sensor.props.read_fn, 'module_read');
  assert.equal(publisher.props.topic, 'temperature');
  assert.equal(subscriber.props.topic, 'temperature');
  assert.equal(task.props.run_fn, undefined);
   assert.equal(task.props?.period_ms, 10); // task.tick 的默认周期属于蓝图契约
  assert.equal(topic.props.topic, 'temperature');
   assert.ok(model.links.some((link) => link.from === 'task1.tick' && link.to === 'sensor1.run'));
   assert.ok(model.links.some((link) => link.from === 'sensor1.value' && link.to === 'proc1.in'));
  assert.ok(model.links.some((link) => link.from === 'mod1.publish_pub1' && link.to === 'topic1.pub'));
  assert.ok(model.links.some((link) => link.from === 'topic1.sub' && link.to === 'mod1.subscribe_sub1'));
  assert.ok(model.components[1].y < 0 || model.components[1].x < 0, `sensor1 应有负坐标：${JSON.stringify(model.components[1])}`);
  // 函数清单来自源码扫描（open_project.functions）
  const opened2 = await rpc('project.open', { path: projectPath });
  assert.ok(Array.isArray(opened2.result.functions));

  // 保存后草稿干净
  assert.ok(await page.locator('[data-id="bp-save"]').isDisabled());

  // 树导航：点主蓝图回根层；点模块进入子蓝图
  await page.click('[data-id="bp-tree-root"]');
  await page.waitForSelector('[data-id="bp-node-mod1"]');
  await page.click('[data-id="bp-tree-node-mod1"]');
  await page.waitForSelector('[data-id="bp-node-sensor1"]');
});

test('蓝图：状态机与状态节点在当前画布同层展示', async () => {
  if (await page.locator('[data-id="editor"]').count() === 0) {
    await page.fill('[data-id="project-path"]', projectPath);
    await page.click('[data-id="open"]');
    await page.waitForSelector('[data-id="editor"]');
  }
  await page.click('[data-id="tab-blueprint"]');
  if (!(await page.locator('[data-id="bp-tree-root"]').isVisible())) await page.click('[data-id="act-blueprint"]');
  await page.waitForSelector('[data-id="bp-canvas"]');
  await page.click('[data-id="bp-tree-root"]');
  await page.waitForSelector('[data-id="bp-node-mod1"]');
  assert.equal(await page.locator('[data-id="palette-state.machine"]').count(), 0);
  await page.click('[data-id="palette-state.state"]');
  await page.waitForSelector('[data-id="bp-node-state1"]');
  await page.click('[data-id="palette-state.state"]');
  await page.waitForSelector('[data-id="bp-node-state2"]');
  await page.click('[data-id="palette-state.branch"]');
  await page.waitForSelector('[data-id="bp-node-branch1"]');
  await page.click('[data-id="bp-node-branch1"]');
  await page.fill('input[aria-label="成立事件"]', 'start');
  await page.fill('input[aria-label="否事件"]', 'stop');

  const connect = async (from, to) => {
    const source = await page.locator(`[data-port="${from}"]`).boundingBox();
    const target = await page.locator(`[data-port="${to}"]`).boundingBox();
    await page.mouse.move(source.x + source.width / 2, source.y + source.height / 2);
    await page.mouse.down();
    await page.mouse.move(target.x + target.width / 2, target.y + target.height / 2, { steps: 6 });
    await page.mouse.up();
  };
  await connect('state1|out|0|run|event', 'branch1|in|0|in|event');
  assert.equal(await page.locator('[data-id^="bp-edge-"]').count(), 3);
  await connect('branch1|out|0|true|event', 'state2|in|0|enter|event');
  assert.equal(await page.locator('[data-id^="bp-edge-"]').count(), 4);
  await connect('branch1|out|1|false|event', 'state1|in|0|enter|event');
  assert.equal(await page.locator('[data-id^="bp-edge-"]').count(), 5);

  await page.click('[data-id="bp-save"]');
  await page.waitForFunction(() => document.querySelector('[data-id="bp-save"]')?.hasAttribute('disabled'), { timeout: 30000 });
  const res = await rpc('file.read', { path: projectPath, name: 'efw.json' });
  const model = JSON.parse(res.result.content);
  const states = model.components.filter((component) => component.type === 'state.state' || component.type === 'state.branch');
  assert.equal(states.length, 3, JSON.stringify(model.components));
  assert.equal(states.every((component) => component.props.machine === 'main'), true);
  assert.equal(states.find((component) => component.id === 'state1').props.initial, 'yes');
  assert.equal(states.find((component) => component.id === 'state2').props.initial, 'no');
  assert.equal(model.links.filter((link) => link.to === 'state1.enter').length, 1, '分支 false 出口应能回连初始状态');
});
