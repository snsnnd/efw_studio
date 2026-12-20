// Browser-only diagnostic navigation regressions; the bridge and persistence remain real.
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'vite';
import react from '@vitejs/plugin-react';
import { chromium } from 'playwright';
import { efwBridge } from '../tools/bridge.mjs';

const work = mkdtempSync(join(tmpdir(), 'efw-ui-v2-navigation-'));
let server;
let browser;
let base;
let fixtureNumber = 0;

const connection = (id, fromNode, fromPort, toNode, toPort) => ({
  id, kind: 'connection', channel: 'event',
  from: { node: fromNode, port: fromPort }, to: { node: toNode, port: toPort },
});
const MODEL = {
  version: 2,
  name: 'ui_navigation',
  tick_ms: 1,
  platform: { kind: 'host', profile: 'host_default' },
  components: [
    { id: 'm', type: 'module', source_dir: 'src' },
    { id: 'other', type: 'module', source_dir: 'src/other' },
    { id: 'bus', type: 'event.topic', props: { name: 'bus', mode: 'latest', payload_type: 'void' } },
    { id: 'tick', type: 'task.tick', parent: 'm' },
    { id: 'pub', type: 'event.publisher', parent: 'm', props: { topic_ref: 'bus' } },
    { id: 'target', type: 'task.tick', parent: 'other' },
    // Semantically stale data must not send the canvas into a nonexistent graph.
    { id: 'orphan', type: 'task.tick', parent: 'removed_module' },
  ],
  links: [
    connection('route', 'm', 'publish', 'bus', 'pub'),
    connection('tick_pub', 'tick', 'tick', 'pub', 'run'),
    connection('cross_graph', 'tick', 'tick', 'target', 'run'),
    connection('missing_port', 'tick', 'removed_output', 'pub', 'run'),
    connection('orphan_link', 'removed_source', 'tick', 'removed_destination', 'run'),
  ],
};
const LAYOUT = {
  version: 1,
  nodes: {
    m: { x: 80, y: 120 },
    other: { x: 80, y: 280 },
    bus: { x: 460, y: 120 },
    tick: { x: 80, y: 120 },
    pub: { x: 420, y: 120 },
    target: { x: 2200, y: 1500 },
    orphan: { x: 80, y: 120 },
  },
  views: {},
};
const port = (name) => ({ name, channel: 'event', value_type: 'void' });
const RESOLVED = {
  nodes: [
    { id: 'm', type: 'module', inputs: [], outputs: [port('publish')] },
    { id: 'other', type: 'module', inputs: [], outputs: [] },
    { id: 'bus', type: 'event.topic', inputs: [port('pub')], outputs: [] },
    { id: 'tick', type: 'task.tick', parent: 'm', inputs: [], outputs: [port('tick')] },
    { id: 'pub', type: 'event.publisher', parent: 'm', inputs: [port('run')], outputs: [] },
    { id: 'target', type: 'task.tick', parent: 'other', inputs: [], outputs: [port('tick')] },
  ],
};
const diagnostic = (id, target = {}) => ({
  id, level: 'error', code: 'NAV_TEST', message: `Navigation regression: ${id}`, ...target,
});
const DIAGNOSTICS = [
  diagnostic('child', { node_id: 'target' }),
  diagnostic('module', { node_id: 'm' }),
  diagnostic('root-link', { link_id: 'route' }),
  diagnostic('inner-link', { link_id: 'tick_pub' }),
  diagnostic('cross-link', { link_id: 'cross_graph' }),
  diagnostic('bad-port', { link_id: 'missing_port' }),
  diagnostic('missing-node', { node_id: 'removed_node' }),
  diagnostic('orphan-node', { node_id: 'orphan' }),
  diagnostic('missing-link', { link_id: 'removed_link' }),
  diagnostic('orphan-link', { link_id: 'orphan_link' }),
  diagnostic('source-fallback', { node_id: 'removed_node', file: 'src/view.c', line: 3 }),
  diagnostic('informational'),
];
const selector = (id) => `[data-id="${id}"]`;
const node = (id) => `v2-node-${id}`;
const edge = (id) => `v2-edge-${id}`;

async function rpc(method, params) {
  const response = await fetch(`${base}/rpc`, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ method, params }),
  });
  assert.equal(response.ok, true);
  const reply = await response.json();
  assert.equal(reply.error, undefined, JSON.stringify(reply.error));
  return reply.result;
}

before(async () => {
  server = await createServer({
    configFile: false, root: process.cwd(), logLevel: 'silent',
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

async function withFixture(run, diagnostics = DIAGNOSTICS) {
  const path = join(work, `navigation_${++fixtureNumber}`);
  await rpc('project.create', { path, name: 'ui_navigation' });
  const current = await rpc('file.read', { path, name: 'efw.json' });
  await rpc('file.write', {
    path, name: 'efw.json', content: JSON.stringify(MODEL, null, 2), rev: current.revision,
  });
  writeFileSync(join(path, 'layout.json'), JSON.stringify(LAYOUT, null, 2), 'utf8');
  await rpc('file.write', {
    path, name: 'src/view.c', rev: '',
    content: 'int navigation_first = 1;\nint navigation_second = 2;\nint navigation_target = 3;\n',
  });
  const original = ['efw.json', 'layout.json'].map((name) => readFileSync(join(path, name)));
  const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } });
  page.setDefaultTimeout(30000);
  const errors = [];
  let saves = 0;
  let expectedView = null;
  let checks = 0;
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/rpc', async (route) => {
    const payload = route.request().postDataJSON();
    if (payload.method === 'blueprint.save') saves += 1;
    if (payload.method === 'blueprint.resolve') {
      await route.fulfill({ json: { result: { api_version: 2, resolved: RESOLVED, issues: [] } } });
      return;
    }
    if (payload.method !== 'blueprint.check') {
      await route.continue();
      return;
    }
    checks += 1;
    await route.fulfill({ json: { result: {
      api_version: 2, ok: false, input_fingerprint: null, semantic_hash: null, request_hash: null,
      resolved: RESOLVED, diagnostics, plan: { task_order: ['tick', 'target'] },
    } } });
  });
  const assertReadOnly = async () => {
    assert.equal(saves, expectedView ? 1 : 0, 'diagnostic reveal must never add a blueprint.save beyond an intentional wheel edit');
    assert.deepEqual(readFileSync(join(path, 'efw.json')), original[0], 'navigation and viewport edits must not change the model');
    if (expectedView) {
      const expectedLayout = JSON.parse(original[1]);
      expectedLayout.views.m = expectedView;
      assert.deepEqual(JSON.parse(readFileSync(join(path, 'layout.json'), 'utf8')), expectedLayout, 'only the user wheel viewport may be persisted');
    } else {
      assert.deepEqual(readFileSync(join(path, 'layout.json')), original[1], 'layout.json must remain byte-for-byte unchanged');
    }
    assert.equal(await page.locator(selector('v2-undo')).isDisabled(), true, 'navigation must not create undo history');
  };
  try {
    await page.goto(base);
    await page.locator(selector('project-path')).fill(path);
    await page.locator(selector('open')).click();
    await page.waitForSelector(selector('editor'));
    await page.waitForSelector(selector('v2-canvas'));
    await page.waitForSelector('[data-v2-port="out|m|publish|event"]');
    assert.equal(checks, 0, 'opening only resolves editor metadata');
    await page.locator(selector('act-tools')).click();
    await page.locator(selector('v2-check')).click();
    await page.waitForSelector(selector('v2-stats'));
    await showProblems(page);
    await page.waitForSelector('[data-id="problems-body"] .diag-row.clickable');
    await page.locator(selector('act-explorer')).click();
    await run({ page, assertReadOnly, checkCount: () => checks, expectWheelView: (view) => { expectedView = view; } });
    await assertReadOnly();
  } finally {
    await page.close();
    assert.deepEqual(errors, [], 'the browser must not emit pageerror');
  }
}

async function showProblems(page) {
  if (!(await page.locator(selector('problems-body')).isVisible())) {
    await page.locator(selector('tab-problems')).click();
  }
  await page.waitForSelector(selector('problems-body'));
}

async function activate(page, id, surface = 'collapsed problems', key) {
  if (surface !== 'problems' && await page.locator(selector('problems-body')).isVisible()) {
    await page.locator(selector('panel-close')).click();
  }
  await showProblems(page);
  const index = DIAGNOSTICS.findIndex((item) => item.id === id);
  assert.ok(index >= 0, `unknown diagnostic ${id}`);
  const row = page.locator(selector(`problem-${index}`));
  if (key) {
    await row.focus();
    await row.press(key);
  } else {
    await row.click();
  }
}

async function enterModule(page) {
  await page.locator(selector(node('m'))).dblclick();
  await page.waitForSelector(selector(node('tick')));
}

async function rootGraph(page) {
  await page.locator('button.bp-crumb', { hasText: '主蓝图' }).click();
  await page.waitForSelector(selector(node('bus')));
}

// Selection alone is insufficient: the SVG group itself must own keyboard focus.
// Measure card bounds within the canvas wrap, not just the browser viewport.
async function assertRevealed(page, targetId, nodeIds) {
  await page.waitForFunction(({ targetId }) => {
    const target = document.querySelector(`[data-id="${targetId}"]`);
    return target?.tagName.toLowerCase() === 'g'
      && target === document.activeElement && target.classList.contains('is-selected');
  }, { targetId });
  await page.waitForFunction((nodeIds) => {
    const wrap = document.querySelector('[data-id="v2-canvas"]')?.getBoundingClientRect();
    const cards = nodeIds.map((id) => document.querySelector(`[data-id="v2-node-${id}"] .bp-card`)?.getBoundingClientRect());
    if (!wrap || cards.some((card) => !card)) return false;
    const left = Math.min(...cards.map((card) => card.left));
    const right = Math.max(...cards.map((card) => card.right));
    const top = Math.min(...cards.map((card) => card.top));
    const bottom = Math.max(...cards.map((card) => card.bottom));
    return left >= wrap.left && right <= wrap.right && top >= wrap.top && bottom <= wrap.bottom
      && Math.abs((left + right - wrap.left - wrap.right) / 2) < 3
      && Math.abs((top + bottom - wrap.top - wrap.bottom) / 2) < 3;
  }, nodeIds);
  const wrap = await page.locator(selector('v2-canvas')).boundingBox();
  const group = await page.locator(selector(targetId)).boundingBox();
  assert.ok(wrap && group);
  assert.ok(group.x >= wrap.x - 3 && group.x + group.width <= wrap.x + wrap.width + 3, 'focused SVG group must be horizontally contained');
  assert.ok(group.y >= wrap.y - 3 && group.y + group.height <= wrap.y + wrap.height + 3, 'focused SVG group must be vertically contained');
}

async function canvasState(page) {
  return page.locator(selector('v2-canvas-root')).evaluate((root) => ({
    graph: root.querySelector('.bp-crumbs')?.textContent,
    nodes: [...root.querySelectorAll('g.bp-node')].map((item) => item.getAttribute('data-id')),
    selected: [...root.querySelectorAll('g.is-selected')].map((item) => item.getAttribute('data-id')),
    transform: root.querySelector('.bp-svg > g')?.getAttribute('transform'),
  }));
}

// Explicitly serial: each test gets a fresh project and browser context, sharing only Vite/bridge.
describe('v2 diagnostic navigation in Chromium', { concurrency: false }, () => {
  test('Problems reveal across graphs, select links, center, and focus SVG groups', async () => {
    await withFixture(async ({ page, assertReadOnly }) => {
      await page.clock.install();
      await activate(page, 'child', 'problems');
      await assertRevealed(page, node('target'), ['target']);
      assert.equal(await page.locator(selector(node('m'))).count(), 0);
      assert.match(await page.locator('.bp-crumbs').textContent(), /other/);

      await activate(page, 'module');
      await assertRevealed(page, node('m'), ['m']);
      assert.equal(await page.locator(selector(node('target'))).count(), 0);

      await enterModule(page);
      await activate(page, 'root-link', 'problems');
      await assertRevealed(page, edge('route'), ['m', 'bus']);
      assert.equal(await page.locator(selector(node('tick'))).count(), 0);

      await activate(page, 'inner-link');
      await assertRevealed(page, edge('tick_pub'), ['tick', 'pub']);
      assert.equal(await page.locator(selector(node('bus'))).count(), 0);
      assert.match(await page.locator('.bp-crumbs').textContent(), /m/);
      await page.clock.runFor(700);
      await assertReadOnly();
    });
  });

  test('unrenderable cross-graph and missing-port links reveal their source endpoint with an explanation', async () => {
    await withFixture(async ({ page }) => {
      for (const [id, surface] of [['cross-link', 'problems'], ['bad-port', 'collapsed problems']]) {
        await activate(page, id, surface);
        await assertRevealed(page, node('tick'), ['tick']);
        assert.match(await page.locator(selector('v2-canvas-message')).textContent(), /连线.*端点/);
        assert.equal(await page.locator(selector(edge(id === 'cross-link' ? 'cross_graph' : 'missing_port'))).count(), 0);
        await rootGraph(page);
      }
    });
  });

  test('missing and orphan node/link targets preserve graph, selection, and viewport', async () => {
    await withFixture(async ({ page }) => {
      await enterModule(page);
      await page.locator(selector(node('pub'))).click();
      const before = await canvasState(page);
      assert.deepEqual(before.selected, [node('pub')]);
      for (const [id, surface] of [
        ['missing-node', 'problems'], ['orphan-node', 'collapsed problems'],
        ['missing-link', 'collapsed problems'], ['orphan-link', 'problems'],
      ]) {
        await activate(page, id, surface);
        await page.waitForFunction(() => document.querySelector('[data-id="v2-canvas-message"]')?.textContent.includes('目标已不存在'));
        assert.deepEqual(await canvasState(page), before, `${id} must not navigate or clear selection`);
      }
    });
  });

  test('an invalid canvas target falls back to a source file that is already open', async () => {
    await withFixture(async ({ page }) => {
      await page.locator(selector('file-src/view.c')).click();
      await page.waitForSelector('.monaco-editor');
      await page.locator(selector('tab-blueprint')).click();
      await enterModule(page);
      await activate(page, 'source-fallback', 'problems');
      await page.waitForSelector('.monaco-editor');
      await page.waitForFunction(() => {
        const editor = document.querySelector('.monaco-editor');
        const active = document.activeElement;
        return editor?.contains(active) && [...document.querySelectorAll('.statusbar .sb-item')].some((item) => /行 3，列 1/.test(item.textContent));
      });
      assert.equal(await page.locator(selector('status-file')).textContent(), 'src/view.c');
      assert.equal(await page.locator(selector('v2-canvas-root')).count(), 0, 'an existing source tab must switch the view back to source');
      await page.waitForFunction(() => document.querySelector('.monaco-editor .view-lines')?.textContent.includes('navigation_target'));
      await page.locator(selector('tab-blueprint')).click();
      await page.waitForSelector(selector(node('tick')));
      assert.equal(await page.locator(selector(node('target'))).count(), 0);
    });
  });

  test('repeated activation focuses anew without recapturing manual graph/selection or source remounts', async () => {
    await withFixture(async ({ page, checkCount }) => {
      await activate(page, 'child');
      await assertRevealed(page, node('target'), ['target']);
      await rootGraph(page);
      await page.locator(selector(node('bus'))).click();
      const manual = await canvasState(page);
      assert.deepEqual(manual.selected, [node('bus')]);
      // Allow React effects to settle without a real-time sleep.
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      assert.deepEqual(await canvasState(page), manual, 'handled requests must not recapture manual navigation');

      await activate(page, 'child');
      await assertRevealed(page, node('target'), ['target']);
      // Remount directly after a diagnostic; a component-local handled token is not sufficient.
      const checks = checkCount();
      await page.locator(selector('file-src/view.c')).click();
      await page.waitForSelector('.monaco-editor');
      await page.locator(selector('tab-blueprint')).click();
      await page.waitForSelector(selector(node('target')));
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      assert.equal(await page.locator(selector(node('m'))).count(), 0, 'source remount retains the shared graph without replaying a consumed target');
      assert.deepEqual((await canvasState(page)).selected, []);
      assert.equal(checkCount(), checks, 'source remount must not restart blueprint.check');

      await activate(page, 'inner-link');
      await assertRevealed(page, edge('tick_pub'), ['tick', 'pub']);
      await page.locator(selector(node('pub'))).click();
      assert.deepEqual((await canvasState(page)).selected, [node('pub')]);
      await activate(page, 'inner-link');
      await assertRevealed(page, edge('tick_pub'), ['tick', 'pub']);
    });
  });

  for (const surface of ['problems', 'collapsed problems']) {
    test(`${surface} rows support Enter and Space activation`, async () => {
      await withFixture(async ({ page }) => {
        await activate(page, 'child', surface, 'Enter');
        await assertRevealed(page, node('target'), ['target']);
        await activate(page, 'root-link', surface, 'Space');
        await assertRevealed(page, edge('route'), ['m', 'bus']);
      });
    });
  }

  const ordered = [
    diagnostic('skip-first'),
    DIAGNOSTICS.find((item) => item.id === 'child'),
    DIAGNOSTICS.find((item) => item.id === 'root-link'),
    DIAGNOSTICS.find((item) => item.id === 'inner-link'),
    DIAGNOSTICS.find((item) => item.id === 'module'),
    diagnostic('skip-last'),
  ];
  const orderedTargets = [
    [node('target'), ['target']], [edge('route'), ['m', 'bus']],
    [edge('tick_pub'), ['tick', 'pub']], [node('m'), ['m']],
  ];
  for (const direction of ['forward', 'backward']) {
    test(`F8 ${direction} starts at the correct end, skips unlocated rows, and wraps node/link-only diagnostics`, async () => {
      await withFixture(async ({ page }) => {
        const key = direction === 'forward' ? 'F8' : 'Shift+F8';
        const targets = direction === 'forward' ? orderedTargets : [...orderedTargets].reverse();
        for (const [id, nodes] of [...targets, targets[0]]) {
          await page.keyboard.press(key);
          await assertRevealed(page, id, nodes);
        }
        await page.keyboard.press(direction === 'forward' ? 'Shift+F8' : 'F8');
        await assertRevealed(page, ...targets.at(-1));
      }, ordered);
    });
  }

  for (const transition of ['same-graph diagnostic', 'cross-graph diagnostic', 'manual graph', 'source remount']) {
    test(`module wheel draft stays scoped and navigation adds no write: ${transition}`, async () => {
      await withFixture(async ({ page, assertReadOnly, expectWheelView }) => {
        await enterModule(page);
        const time = new Date('2030-01-01T00:00:00Z');
        await page.clock.install({ time });
        await page.clock.pauseAt(new Date(time.getTime() + 1000));
        const before = (await canvasState(page)).transform;
        const canvas = await page.locator(selector('v2-canvas')).boundingBox();
        assert.ok(canvas);
        await page.mouse.move(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2);
        const changed = page.locator('[data-id="v2-canvas"] .bp-svg > g').evaluate((element) => new Promise((resolve) => {
          const original = element.getAttribute('transform');
          const observer = new MutationObserver(() => {
            if (element.getAttribute('transform') === original) return;
            observer.disconnect();
            resolve();
          });
          observer.observe(element, { attributes: true, attributeFilter: ['transform'] });
        }));
        await page.mouse.wheel(0, -120);
        await changed;
        await page.clock.runFor(32);
        const wheelTransform = (await canvasState(page)).transform;
        assert.notEqual(wheelTransform, before, 'a real wheel event must change the module viewport and queue one delayed save');
        const [, tx, ty, scale] = wheelTransform.match(/^translate\(([^ ]+) ([^)]+)\) scale\(([^)]+)\)$/);
        expectWheelView({ tx: Number(tx), ty: Number(ty), scale: Number(scale) });

        if (transition === 'same-graph diagnostic') await activate(page, 'inner-link');
        else if (transition === 'cross-graph diagnostic') await activate(page, 'root-link', 'problems');
        else if (transition === 'manual graph') await rootGraph(page);
        else {
          await page.locator(selector('file-src/view.c')).click();
          await page.waitForSelector(selector('v2-canvas-root'), { state: 'detached' });
        }
        await page.clock.runFor(1100);
        await page.waitForFunction(() => document.querySelector('[data-id="v2-save-state"]')?.textContent.includes('已保存'));
        if (transition === 'same-graph diagnostic') await assertRevealed(page, edge('tick_pub'), ['tick', 'pub']);
        else if (transition === 'cross-graph diagnostic') await assertRevealed(page, edge('route'), ['m', 'bus']);
        else if (transition === 'source remount') {
          await page.locator(selector('tab-blueprint')).click();
          await page.waitForSelector(selector(node('tick')));
        }
        await assertReadOnly();
      });
    });
  }
});
