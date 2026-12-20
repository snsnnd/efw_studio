import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'vite';
import react from '@vitejs/plugin-react';
import { chromium } from 'playwright';
import { efwBridge } from '../tools/bridge.mjs';

const work = mkdtempSync(join(tmpdir(), 'efw-ui-v2-layout-'));
const viewports = [
  { width: 1440, height: 1000 },
  { width: 1024, height: 800 },
  { width: 760, height: 850 },
  { width: 480, height: 850 },
];
const longFunction = 'read_sensor_with_a_deliberately_long_unindexed_function_identifier_that_must_not_expand_the_inspector';
const MODEL = {
  version: 2,
  name: 'ui_layout',
  tick_ms: 1,
  platform: { kind: 'host', profile: 'host_default' },
  components: [
    { id: 'm', type: 'module', label: 'Environmental monitoring module with a deliberately long display label', source_dir: 'src' },
    { id: 'tick', type: 'task.tick', parent: 'm' },
    {
      id: 'src',
      type: 'sensor.custom',
      label: 'Temperature acquisition sensor with a deliberately long display label',
      parent: 'm',
      ports: { inputs: [], outputs: [{ name: 'value', value_type: 'f32' }] },
      bindings: {
        init: { function: `init_${longFunction}`, args: [], returns: { kind: 'void' } },
        run: { function: longFunction, args: [], returns: { kind: 'value', port: 'value' } },
      },
    },
    { id: 'pub', type: 'event.publisher', parent: 'm', props: { topic_ref: 'bus' } },
    { id: 'bus', type: 'event.topic', props: { name: 'bus', mode: 'latest', payload_type: 'void' } },
  ],
  links: [
    { id: 'route_pub', kind: 'connection', channel: 'event', from: { node: 'm', port: 'publish_pub' }, to: { node: 'bus', port: 'pub' } },
    { id: 'tick_pub', kind: 'connection', channel: 'event', from: { node: 'tick', port: 'tick' }, to: { node: 'pub', port: 'run' } },
  ],
};
const LAYOUT = {
  version: 1,
  nodes: {
    m: { x: 40, y: 80 },
    bus: { x: 340, y: 80 },
    tick: { x: 40, y: 80 },
    src: { x: 340, y: 80 },
    pub: { x: 640, y: 80 },
  },
  views: {},
};
let server;
let browser;
let base;
let projectPath;

async function rpc(method, params) {
  const response = await fetch(`${base}/rpc`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ method, params }),
  });
  assert.equal(response.ok, true);
  const result = await response.json();
  assert.equal(result.error, undefined, JSON.stringify(result.error));
  return result.result;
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
  projectPath = join(work, 'ui_layout');
  await rpc('project.create', { path: projectPath, name: 'ui_layout' });
  const current = await rpc('file.read', { path: projectPath, name: 'efw.json' });
  await rpc('file.write', { path: projectPath, name: 'efw.json', content: JSON.stringify(MODEL, null, 2), rev: current.revision });
  writeFileSync(join(projectPath, 'layout.json'), JSON.stringify(LAYOUT, null, 2), 'utf8');
  browser = await chromium.launch({ headless: true });
});

after(async () => {
  try {
    if (browser) await browser.close();
  } finally {
    try {
      if (server) await server.close();
    } finally {
      rmSync(work, { recursive: true, force: true });
    }
  }
});

function rgba(value) {
  const parts = value.match(/^rgba?\(([^)]+)\)$/)?.[1].split(/[\s,\/]+/).filter(Boolean).map(Number);
  assert.ok(parts && parts.length >= 3 && parts.every(Number.isFinite), `Expected computed RGB color, got ${value}`);
  return [parts[0] / 255, parts[1] / 255, parts[2] / 255, parts[3] ?? 1];
}

function composite(foreground, background) {
  const alpha = foreground[3] + background[3] * (1 - foreground[3]);
  return [...foreground.slice(0, 3).map((channel, index) => (
    (channel * foreground[3] + background[index] * background[3] * (1 - foreground[3])) / alpha
  )), alpha];
}

function luminance(color) {
  return color.slice(0, 3).reduce((sum, channel, index) => {
    const linear = channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
    return sum + linear * [0.2126, 0.7152, 0.0722][index];
  }, 0);
}

function assertContrast(foreground, background, label) {
  const surface = rgba(background);
  const ink = composite(rgba(foreground), surface);
  const a = luminance(ink);
  const b = luminance(surface);
  const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  assert.ok(ratio >= 4.5, `${label}: contrast ${ratio.toFixed(2)} < 4.5 (${foreground} on ${background})`);
}

async function settleLayout(page) {
  await page.waitForFunction(() => {
    const elements = ['.v2-page', '.v2-canvas-bar', '[data-id="v2-canvas"]'];
    if (!document.querySelector('.bp-props')?.hidden) elements.push('.bp-props');
    const signature = elements.map((selector) => {
      const element = document.querySelector(selector);
      if (!element) return '';
      const rect = element.getBoundingClientRect();
      return [rect.x, rect.y, rect.width, rect.height].join(',');
    }).join('|');
    const stable = signature === window.__v2LayoutSignature;
    window.__v2LayoutSignature = signature;
    return stable && elements.every((selector) => document.querySelector(selector)?.getBoundingClientRect().width > 0);
  });
}

async function setExplorer(page, open) {
  const sidebar = page.locator('.sidebar');
  if (await sidebar.isVisible() !== open) {
    await page.evaluate(() => {
      if (document.activeElement instanceof Element) document.activeElement.blur?.();
      document.body.focus();
    });
    await page.keyboard.press('Control+b');
  }
  await page.waitForFunction((expected) => {
    const sidebar = document.querySelector('.sidebar');
    return !!sidebar && !sidebar.hidden === expected;
  }, open);
  await settleLayout(page);
}

async function assertLayout(page, label) {
  await page.locator('[data-id="v2-canvas-root"]').waitFor();
  assert.equal(await page.locator('.v2-workspace-head, .v2-details').count(), 0, `${label}: reports must not occupy the canvas workspace`);
  const geometry = await page.evaluate(() => {
    const rect = (element) => {
      const box = element.getBoundingClientRect();
      return { left: box.left, right: box.right, top: box.top, bottom: box.bottom, width: box.width, height: box.height };
    };
    const workspace = document.querySelector('.v2-page');
    const toolbar = document.querySelector('.v2-canvas-bar');
    const inspector = document.querySelector('.bp-props');
    return {
      overflow: [document.documentElement, document.body, document.querySelector('.editor-view'), workspace].map((element) => ({
        name: element.className || element.tagName, scroll: element.scrollWidth, client: element.clientWidth,
      })),
      toolbar: rect(toolbar),
      controls: [...toolbar.querySelectorAll('button')].map((element) => ({ name: element.textContent, ...rect(element) })),
      inspector: rect(inspector), inspectorHidden: inspector.hidden,
      inspectorScroll: inspector.scrollWidth, inspectorClient: inspector.clientWidth,
      fields: [...inspector.querySelectorAll('input:not([type="checkbox"]), select')].map((element) => ({ name: element.getAttribute('aria-label'), ...rect(element) })),
      canvas: rect(document.querySelector('[data-id="v2-canvas"]')),
      workspace: rect(workspace),
      canvasRoot: rect(document.querySelector('[data-id="v2-canvas-root"]')),
    };
  });
  for (const box of geometry.overflow) {
    assert.ok(box.scroll <= box.client + 1, `${label}: ${box.name} horizontal overflow ${box.scroll} > ${box.client}`);
  }
  for (const control of geometry.controls) {
    assert.ok(control.width > 0 && control.height > 0, `${label}: toolbar control has no size: ${control.name}`);
    assert.ok(control.left >= geometry.toolbar.left - 1 && control.right <= geometry.toolbar.right + 1
      && control.top >= geometry.toolbar.top - 1 && control.bottom <= geometry.toolbar.bottom + 1,
    `${label}: toolbar control escapes toolbar: ${control.name}`);
  }
  assert.ok(geometry.canvas.width > 80 && geometry.canvas.height > 120, `${label}: the canvas must remain usable`);
  assert.ok(geometry.canvasRoot.top >= geometry.workspace.top - 1 && geometry.canvasRoot.bottom <= geometry.workspace.bottom + 1,
    `${label}: canvas must fit the workspace without a report-page scroll`);
  assert.ok(geometry.canvasRoot.height >= geometry.workspace.height - 4, `${label}: canvas must fill the central workspace`);
  if (!geometry.inspectorHidden) {
    assert.ok(geometry.inspector.width >= Math.min(200, geometry.workspace.width - 2) && geometry.inspector.height > 0,
      `${label}: inspector must have readable positive dimensions`);
    assert.ok(geometry.inspectorScroll <= geometry.inspectorClient + 1, `${label}: inspector content overflows horizontally`);
    for (const field of geometry.fields) {
      assert.ok(field.width >= 60 && field.left >= geometry.inspector.left - 1 && field.right <= geometry.inspector.right + 1,
        `${label}: inspector field must remain readable and contained: ${field.name}`);
    }
  }
  for (const id of ['v2-fit', 'v2-open-library', 'v2-toggle-inspector', 'v2-undo', 'v2-redo']) {
    assert.equal(await page.locator(`[data-id="${id}"]`).isVisible(), true, `${label}: ${id} must remain visible`);
  }
  for (const id of ['v2-add-type', 'v2-add-node']) {
    assert.equal(await page.locator(`[data-id="${id}"]`).count(), 0, `${label}: dropdown creation must be replaced by the library tree`);
  }
}

async function assertNodeStyles(page, theme, label) {
  const nodes = await page.locator('.bp-node').evaluateAll((elements) => elements.map((element) => {
    const body = element.querySelector('.bp-card');
    const head = element.querySelector('.bp-card-head');
    const box = (item) => {
      const bounds = item.getBBox();
      return { x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height };
    };
    return {
      id: element.getAttribute('data-id'),
      body: box(body),
      head: box(head),
      bodyFill: getComputedStyle(body).fill,
      headFill: getComputedStyle(head).fill,
      texts: [...element.querySelectorAll('.bp-node-title, .bp-node-type, .bp-node-meta, .bp-port-label')].map((text) => ({
        className: text.getAttribute('class'),
        text: text.textContent,
        fill: getComputedStyle(text).fill,
        ...box(text),
      })),
    };
  }));
  assert.ok(nodes.length > 0, `${label}: expected visible graph nodes`);
  for (const node of nodes) {
    assert.equal(node.body.width, 220, `${label}: ${node.id} body width`);
    assert.equal(node.head.height, 48, `${label}: ${node.id} header height`);
    assert.ok(node.body.height >= 48 + 24 + 26, `${label}: ${node.id} body must include port row and metadata padding`);
    for (const [part, fill] of [['body', node.bodyFill], ['header', node.headFill]]) {
      assert.notEqual(fill, 'none', `${label}: ${node.id} ${part} needs explicit fill`);
      const color = rgba(fill);
      assert.equal(color[3], 1, `${label}: ${node.id} ${part} must be opaque`);
      assert.ok(color.slice(0, 3).some((channel) => channel > 0), `${label}: ${node.id} ${part} must not fall back to SVG black`);
      assert.ok(theme === 'light' ? luminance(color) > 0.5 : luminance(color) < 0.25,
        `${label}: ${node.id} ${part} must follow ${theme} theme (${fill})`);
    }
    for (const text of node.texts) {
      assert.ok(text.width > 0 && text.height > 0, `${label}: ${node.id} ${text.className} must render text`);
      assert.ok(text.x >= node.body.x - 0.5 && text.x + text.width <= node.body.x + node.body.width + 0.5
        && text.y >= node.body.y - 0.5 && text.y + text.height <= node.body.y + node.body.height + 0.5,
      `${label}: ${node.id} ${text.className} escapes node body: ${JSON.stringify(text)}`);
      const inHeader = text.className === 'bp-node-title' || text.className === 'bp-node-type';
      if (inHeader) assert.ok(text.y + text.height <= node.head.height + 0.5, `${label}: title/type must fit header`);
      assertContrast(text.fill, inHeader ? node.headFill : node.bodyFill, `${label}: ${node.id} ${text.className}`);
    }
    const title = node.texts.find((text) => text.className === 'bp-node-title');
    const type = node.texts.find((text) => text.className === 'bp-node-type');
    assert.ok(title.x + title.width <= type.x + 0.5 || type.x + type.width <= title.x + 0.5
      || title.y + title.height <= type.y + 0.5 || type.y + type.height <= title.y + 0.5,
    `${label}: ${node.id} title and type must not overlap`);
  }
}

async function assertPrimaryContrast(page, label) {
  const colors = await page.locator('.v2-workspace-head h2, .v2-workspace-status, .bp-props-head b, .bp-field > span, .v2-inspector-section > b, .v2-canvas-bar button:not(:disabled), .v2-canvas-bar select:not(:disabled)').evaluateAll((elements) => elements.map((element) => {
    const backgrounds = [];
    for (let ancestor = element; ancestor; ancestor = ancestor.parentElement) backgrounds.push(getComputedStyle(ancestor).backgroundColor);
    return { text: element.textContent, foreground: getComputedStyle(element).color, backgrounds };
  }));
  assert.ok(colors.length > 0);
  for (const color of colors) {
    const background = color.backgrounds.reverse().reduce((surface, paint) => composite(rgba(paint), surface), [1, 1, 1, 1]);
    const rgb = `rgb(${background.slice(0, 3).map((channel) => channel * 255).join(', ')})`;
    assertContrast(color.foreground, rgb, `${label}: ${color.text.trim().slice(0, 60)}`);
  }
}

async function assertSelectionAndFocus(page) {
  const node = page.locator('[data-id="v2-node-m"]');
  const before = await node.locator('.bp-card').evaluate((element) => ({ stroke: getComputedStyle(element).stroke, width: getComputedStyle(element).strokeWidth }));
  await node.click();
  await page.waitForFunction(() => document.querySelector('[data-id="v2-node-m"]')?.classList.contains('is-selected'));
  const selected = await node.locator('.bp-card').evaluate((element) => ({ stroke: getComputedStyle(element).stroke, width: getComputedStyle(element).strokeWidth }));
  assert.notDeepEqual(selected, before, 'clicking a root card must change its selection border');
  await node.focus();
  const focused = await node.evaluate((element) => {
    const nodeStyle = getComputedStyle(element);
    const cardStyle = getComputedStyle(element.querySelector('.bp-card'));
    return {
      active: document.activeElement === element,
      outline: nodeStyle.outlineStyle !== 'none' && parseFloat(nodeStyle.outlineWidth) > 0 && nodeStyle.outlineColor !== 'rgba(0, 0, 0, 0)',
      stroke: cardStyle.stroke !== 'none' && cardStyle.stroke !== 'rgba(0, 0, 0, 0)' && parseFloat(cardStyle.strokeWidth) > 0,
      shadow: nodeStyle.boxShadow !== 'none',
    };
  });
  assert.equal(focused.active, true, 'SVG node must receive keyboard focus');
  assert.ok(focused.outline || focused.stroke || focused.shadow, 'focused SVG node needs a visible ring or stroke');
}

for (const theme of ['light', 'dark']) {
  test(`v2 workspace layout, typography and contrast: ${theme}`, async (t) => {
    const page = await browser.newPage({ colorScheme: theme, viewport: viewports[0] });
    page.setDefaultTimeout(60000);
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    try {
      await page.goto(base);
      await page.fill('[data-id="project-path"]', projectPath);
      await page.click('[data-id="open"]');
      await page.locator('[data-id="v2-canvas"]').waitFor();
      await page.locator('[data-v2-port="out|m|publish_pub|event"]').waitFor();
      assert.match(await page.locator('[data-id="v2-check-state"]').textContent(), /未检查/);
      await setExplorer(page, false);
      await page.locator('[data-id="v2-fit"]').click();
      await settleLayout(page);
      await assertSelectionAndFocus(page);
      for (const graph of ['root', 'module']) {
        if (graph === 'module') {
          await page.setViewportSize(viewports[0]);
          await setExplorer(page, false);
          await page.locator('[data-id="v2-node-m"]').dblclick();
          await page.locator('[data-id="v2-node-src"]').waitFor();
          await page.locator('[data-id="v2-node-src"]').focus();
          await page.locator('[data-id="v2-binding-editor"]').waitFor();
          assert.equal(await page.locator('select[aria-label="run 函数"]').inputValue(), longFunction);
        }
        for (const viewport of viewports) {
          await page.setViewportSize(viewport);
          for (const explorer of [false, true]) {
            const label = `${theme} ${viewport.width}x${viewport.height} ${graph} explorer=${explorer}`;
            await t.test(label, async () => {
              await setExplorer(page, explorer);
              await page.locator('[data-id="v2-fit"]').evaluate((element) => element.click());
              await settleLayout(page);
              await assertLayout(page, label);
              await assertNodeStyles(page, theme, label);
              await assertPrimaryContrast(page, label);
              if (graph === 'root' && !explorer && [1440, 480].includes(viewport.width)) {
                const path = join(tmpdir(), `efw-studio-layout-${theme}-${viewport.width}.png`);
                await page.screenshot({ path, fullPage: true });
                t.diagnostic(`Screenshot: ${path}`);
              }
              assert.deepEqual(errors, [], `${label}: no uncaught page errors`);
            });
          }
        }
      }
      assert.deepEqual(errors, []);
    } finally {
      await page.close();
    }
  });
}
