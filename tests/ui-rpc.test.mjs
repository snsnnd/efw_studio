// RPC transport parity: HTTP and Electron must preserve structured errors and timeouts.
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server = null;
let rpc = null;
const originalFetch = globalThis.fetch;

before(async () => {
  server = await createServer({
    configFile: false,
    root: process.cwd(),
    logLevel: 'silent',
    appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
  });
  rpc = await server.ssrLoadModule('/ui/rpc.ts');
});

after(async () => {
  globalThis.fetch = originalFetch;
  delete globalThis.window;
  delete globalThis.EventSource;
  if (server) await server.close();
});

function response(body, status = 200) {
  return new Response(typeof body === 'string' ? body : JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

async function expectCode(work, code) {
  await assert.rejects(work, (error) => error?.code === code);
}

test('HTTP 保留结构化后端错误码', async () => {
  globalThis.fetch = async () => response({ error: { code: 'CONFLICT', message: 'stale' } }, 409);
  await expectCode(rpc.call('file.write', {}, 100), 'CONFLICT');
});

test('HTTP malformed JSON 和 malformed envelope 返回 PROTOCOL', async () => {
  globalThis.fetch = async () => response('not-json', 200);
  await expectCode(rpc.call('bad.json', {}, 100), 'PROTOCOL');
  globalThis.fetch = async () => response({ ok: true }, 200);
  await expectCode(rpc.call('bad.envelope', {}, 100), 'PROTOCOL');
});

test('HTTP 超时不会无限等待', async () => {
  globalThis.fetch = () => new Promise(() => {});
  await expectCode(rpc.call('hang', {}, 10), 'TIMEOUT');
});

test('Electron 保留结构化错误码，并共享 timeout', async () => {
  globalThis.window = {
    efw: {
      call: async () => { throw { code: 'UNSUPPORTED', message: 'v1' }; },
      onEvent: () => () => {},
    },
  };
  await expectCode(rpc.call('project.open', {}, 100), 'UNSUPPORTED');
  globalThis.window.efw.call = () => new Promise(() => {});
  await expectCode(rpc.call('hang-electron', {}, 10), 'TIMEOUT');
  delete globalThis.window;
});

test('SSE malformed event 通过 PROTOCOL 回调，不抛出 JSON 异常', () => {
  let source;
  class FakeEventSource {
    constructor() { source = this; }
    close() { this.closed = true; }
  }
  globalThis.EventSource = FakeEventSource;
  const errors = [];
  const unsubscribe = rpc.onEvent(() => {}, (error) => errors.push(error));
  source.onmessage({ data: '{oops' });
  assert.equal(errors[0]?.code, 'PROTOCOL');
  unsubscribe();
  assert.equal(source.closed, true);
});
