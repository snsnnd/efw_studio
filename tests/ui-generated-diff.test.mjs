import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server = null;
let summarizeLines = null;

before(async () => {
  server = await createServer({
    configFile: false,
    root: process.cwd(),
    logLevel: 'silent',
    appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
  });
  ({ summarizeLines } = await server.ssrLoadModule('/ui/blueprint/generatedDiff.ts'));
});

after(async () => {
  if (server) await server.close();
});

test('generated diff reports new, unchanged and changed files', () => {
  assert.deepEqual(summarizeLines(null, 'a\nb\n'), { added: 2, removed: 0, changed: true });
  assert.deepEqual(summarizeLines('a\nb\n', 'a\nb\n'), { added: 0, removed: 0, changed: false });
  assert.deepEqual(summarizeLines('a\nb\nc\n', 'a\nc\nd\n'), { added: 1, removed: 1, changed: true });
});

test('generated diff normalizes CRLF and trailing newline', () => {
  assert.equal(summarizeLines('a\r\nb\r\n', 'a\nb\n').changed, false);
});
