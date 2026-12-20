import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server = null;
let selectionReducer = null;

before(async () => {
  server = await createServer({
    configFile: false,
    root: process.cwd(),
    logLevel: 'silent',
    appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
  });
  ({ selectionReducer } = await server.ssrLoadModule('/ui/canvas/useCanvasSelection.ts'));
});

after(async () => {
  if (server) await server.close();
});

const empty = { nodes: [], link: null };

test('canvas selection reducer keeps node/link selection mutually exclusive', () => {
  let state = selectionReducer(empty, { type: 'nodes', ids: ['a', 'b'] });
  assert.deepEqual(state, { nodes: ['a', 'b'], link: null });
  state = selectionReducer(state, { type: 'toggle-node', id: 'a' });
  assert.deepEqual(state, { nodes: ['b'], link: null });
  state = selectionReducer(state, { type: 'link', id: 'l1' });
  assert.deepEqual(state, { nodes: [], link: 'l1' });
  assert.deepEqual(selectionReducer(state, { type: 'clear' }), empty);
});
