// node --test：对真实 stdio 服务做往返——起 Vite 开发桥（桥再 spawn `uv run python -m efw_studio.server`），
// 走 HTTP /rpc 与 SSE /events 验证协议、冲突保护、v1 迁移与 v2 检查/生成。
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'vite';
import { efwBridge } from '../tools/bridge.mjs';

const work = mkdtempSync(join(tmpdir(), 'efw-bridge-'));
const projectPath = join(work, 'switch_demo');
let server = null;
let base = '';

const V2_MODEL = {
  version: 2,
  name: 'switch_demo',
  tick_ms: 1,
  platform: { kind: 'host', profile: 'host_default' },
  components: [
    { id: 'm', type: 'module', source_dir: 'src' },
    { id: 'tick', type: 'task.tick', parent: 'm' },
    { id: 'pub', type: 'event.publisher', parent: 'm', props: { topic_ref: 'bus' } },
    { id: 'bus', type: 'event.topic', props: { name: 'bus', mode: 'latest', payload_type: 'void' } },
  ],
  links: [
    {
      id: 'route_pub',
      kind: 'connection',
      channel: 'event',
      from: { node: 'm', port: 'publish_pub' },
      to: { node: 'bus', port: 'pub' },
    },
    {
      id: 'tick_pub',
      kind: 'connection',
      channel: 'event',
      from: { node: 'tick', port: 'tick' },
      to: { node: 'pub', port: 'run' },
    },
  ],
};

before(async () => {
  server = await createServer({
    configFile: false,
    root: process.cwd(),
    logLevel: 'silent',
    plugins: [efwBridge()],
    optimizeDeps: { disabled: true },
    server: { host: '127.0.0.1', middlewareMode: false, port: 0, strictPort: false, watch: null, hmr: false },
  });
  await server.listen();
  base = `http://127.0.0.1:${server.httpServer.address().port}`;
});

after(async () => {
  if (server) await server.close();
  rmSync(work, { recursive: true, force: true });
});

async function rpc(method, params = {}) {
  const res = await fetch(`${base}/rpc`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ method, params }),
  });
  return res.json();
}

test('project.create → open 往返（v1 进入迁移模式）', async () => {
  const created = await rpc('project.create', { path: projectPath, name: 'switch_demo' });
  assert.equal(created.error, undefined);
  assert.equal(created.result.name, 'switch_demo');
  assert.equal(created.result.mode, 'legacy');
  assert.deepEqual(created.result.files, []);
  assert.ok(readFileSync(join(projectPath, 'efw.json'), 'utf8').includes('"version": 1'));
  assert.ok(existsSync(join(projectPath, 'src')));
  assert.ok(existsSync(join(projectPath, 'board')));

  const opened = await rpc('project.open', { path: projectPath });
  assert.equal(opened.result.path, projectPath);
  assert.equal(opened.result.revision.length, 12);
});

test('file.write 新文件 + file.read 往返', async () => {
  const written = await rpc('file.write', { path: projectPath, name: 'src/app.c', content: 'int x;\n', rev: '' });
  assert.equal(written.error, undefined);
  assert.equal(written.result.content, 'int x;\n');
  const rev = written.result.revision;
  const read = await rpc('file.read', { path: projectPath, name: 'src/app.c' });
  assert.equal(read.result.revision, rev);
  const opened = await rpc('project.open', { path: projectPath });
  assert.ok(opened.result.files.includes('src/app.c'));
});

test('stale revision → CONFLICT，磁盘不被覆盖', async () => {
  const read = await rpc('file.read', { path: projectPath, name: 'src/app.c' });
  writeFileSync(join(projectPath, 'src', 'app.c'), 'int y;\n');
  const conflict = await rpc('file.write', { path: projectPath, name: 'src/app.c', content: 'int x2;\n', rev: read.result.revision });
  assert.equal(conflict.error.code, 'CONFLICT');
  assert.equal(readFileSync(join(projectPath, 'src', 'app.c'), 'utf8'), 'int y;\n');
});

test('project.search 全项目搜索（含 efw.json）', async () => {
  const res = await rpc('project.search', { path: projectPath, query: 'switch_demo' });
  assert.equal(res.error, undefined);
  assert.ok(res.result.files.some((item) => item.name === 'efw.json'));
});

test('v1 迁移 → v2，然后 blueprint.check 与 connection.check', async () => {
  const preview = await rpc('project.migrate.preview', { path: projectPath });
  assert.equal(preview.error, undefined, JSON.stringify(preview.error));
  assert.equal(preview.result.ready, true);
  const committed = await rpc('project.migrate.commit', {
    path: projectPath,
    token: preview.result.token,
    operation_id: 'bridge-migrate-1',
  });
  assert.equal(committed.error, undefined, JSON.stringify(committed.error));
  assert.equal(committed.result.status, 'applied');

  const opened = await rpc('project.open', { path: projectPath });
  assert.equal(opened.result.mode, 'v2');
  const written = await rpc('file.write', {
    path: projectPath,
    name: 'efw.json',
    content: JSON.stringify(V2_MODEL, null, 2),
    rev: opened.result.revision,
  });
  assert.equal(written.error, undefined, JSON.stringify(written.error));

  const checked = await rpc('blueprint.check', { path: projectPath });
  assert.equal(checked.result.ok, true, JSON.stringify(checked.result.diagnostics));
  const link = await rpc('blueprint.connection.check', {
    path: projectPath,
    from_node: 'tick',
    from_port: 'tick',
    to_node: 'pub',
    to_port: 'run',
  });
  assert.equal(link.result.ok, false);
  assert.ok(link.result.diagnostics.some((item) => item.code === 'EFW0302'), JSON.stringify(link.result.diagnostics));
  assert.equal(link.result.channel, 'event');
});

test('generate.v2.preview → commit 写入 generated/', async () => {
  const preview = await rpc('generate.v2.preview', { path: projectPath });
  assert.equal(preview.error, undefined, JSON.stringify(preview.error));
  assert.equal(preview.result.ok, true);
  const committed = await rpc('generate.v2.commit', {
    path: projectPath,
    token: preview.result.token,
    operation_id: 'bridge-generate-1',
  });
  assert.equal(committed.error, undefined, JSON.stringify(committed.error));
  assert.equal(committed.result.ok, true);
  const opened = await rpc('project.open', { path: projectPath });
  assert.ok(opened.result.generated.includes('generated/efw_app.c'));
});

test('未知方法 → BAD_METHOD；坏 JSON → 400', async () => {
  const unknown = await rpc('debug.start', {});
  assert.equal(unknown.error.code, 'BAD_METHOD');
  const legacy = await rpc('project.analyze', { path: projectPath, model: V2_MODEL });
  assert.equal(legacy.error.code, 'BAD_METHOD');
  const bad = await fetch(`${base}/rpc`, { method: 'POST', body: '{oops' });
  assert.equal(bad.status, 400);
});

test('/events SSE 通道在线', async () => {
  const res = await fetch(`${base}/events`);
  assert.equal(res.status, 200);
  assert.match(res.headers.get('content-type'), /text\/event-stream/);
  const reader = res.body.getReader();
  const { value } = await reader.read();
  assert.match(new TextDecoder().decode(value), /: ok/);
  await reader.cancel();
});
