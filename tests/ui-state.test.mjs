// Editor 异步边界的纯逻辑：latest-request gate 与保存响应合并。
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server = null;
let gateModule = null;
let draftModule = null;

before(async () => {
  server = await createServer({
    configFile: false,
    root: process.cwd(),
    logLevel: 'silent',
    appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
  });
  gateModule = await server.ssrLoadModule('/ui/requestGate.ts');
  draftModule = await server.ssrLoadModule('/ui/drafts.ts');
});

after(async () => {
  if (server) await server.close();
});

test('latest-request gate 只接受最后一次请求', () => {
  const gate = gateModule.createLatestRequestGate();
  const first = gate.begin();
  const second = gate.begin();
  assert.equal(gate.isCurrent(first), false);
  assert.equal(gate.isCurrent(second), true);
  gate.invalidate();
  assert.equal(gate.isCurrent(second), false);
});

test('保存响应不覆盖请求期间的新输入', () => {
  const merged = draftModule.mergeSavedDraft(
    { content: 'new text', rev: 'old', dirty: true },
    { content: 'saved text', rev: 'new-rev', dirty: false },
  );
  assert.deepEqual(merged, { content: 'new text', rev: 'new-rev', dirty: true });
});

test('内容一致时保存后清除 dirty', () => {
  const merged = draftModule.mergeSavedDraft(
    { content: 'same', rev: 'old', dirty: true },
    { content: 'same', rev: 'new-rev', dirty: false },
  );
  assert.deepEqual(merged, { content: 'same', rev: 'new-rev', dirty: false });
});
