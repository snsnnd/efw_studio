// node --test：对真实 stdio 服务做往返——起 Vite 开发桥（桥再 spawn `uv run python -m efw_studio.server`），
// 走 HTTP /rpc 与 SSE /events 验证协议、冲突保护、v2 检查/生成。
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

test('project.create → open 往返（蓝图 v2）', async () => {
  const created = await rpc('project.create', { path: projectPath, name: 'switch_demo' });
  assert.equal(created.error, undefined);
  assert.equal(created.result.name, 'switch_demo');
  assert.deepEqual(created.result.files, []);
  assert.ok(readFileSync(join(projectPath, 'efw.json'), 'utf8').includes('"version": 2'));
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

test('写入 v2 模型后 blueprint.check 与 connection.check', async () => {
  const opened = await rpc('project.open', { path: projectPath });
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

test('未完成草稿可解析、局部连线与保存；完整检查仍须手动调用', async () => {
  const path = join(work, 'draft_demo');
  const created = await rpc('project.create', { path, name: 'draft_demo' });
  assert.equal(created.error, undefined);
  const opened = await rpc('project.open', { path });
  const model = structuredClone(V2_MODEL);
  model.name = 'draft_demo';
  model.links = [];
  model.components.push({ id: 'sensor', type: 'sensor.custom', parent: 'm' });
  const before = readFileSync(join(path, 'efw.json'), 'utf8');
  const resolved = await rpc('blueprint.resolve', { path, model });
  assert.equal(resolved.error, undefined, JSON.stringify(resolved.error));
  assert.deepEqual(Object.keys(resolved.result).sort(), ['api_version', 'issues', 'resolved']);
  assert.deepEqual(resolved.result.issues, []);
  const nodes = resolved.result.resolved.nodes;
  assert.ok(nodes.find((node) => node.id === 'm').outputs.some((port) => port.name === 'publish_pub'));
  assert.equal('binding_status' in nodes.find((node) => node.id === 'sensor'), false);
  const connection = await rpc('blueprint.connection.check', {
    path, model, from_node: 'tick', from_port: 'tick', to_node: 'pub', to_port: 'run',
  });
  assert.equal(connection.result.ok, true, JSON.stringify(connection.result.diagnostics));
  assert.equal(readFileSync(join(path, 'efw.json'), 'utf8'), before);
  const saved = await rpc('blueprint.save', {
    path, model, operation_id: 'draft-save-1', revisions: { model: opened.result.revision },
  });
  assert.equal(saved.error, undefined, JSON.stringify(saved.error));
  assert.deepEqual(Object.keys(saved.result).sort(), ['operation_id', 'replayed', 'revisions', 'saved']);
  assert.equal(saved.result.saved, true);
  assert.equal(existsSync(join(path, 'generated')), false);
  const checked = await rpc('blueprint.check', { path });
  assert.equal(checked.result.ok, false);
  assert.ok(checked.result.diagnostics.some((item) => item.node_id === 'sensor'));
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

test('component.list/save/delete 允许工程级 adapter 并拒绝覆盖内置组件', async () => {
  const descriptor = {
    version: 1,
    id: 'project.motor',
    role: 'adapter',
    label: '工程电机',
    category: '输出设备',
    description: '工程级电机适配器。',
    inputs: [
      { name: 'run', channel: 'event', value_type: 'void', label: '执行', description: '执行。' },
      { name: 'target', channel: 'data', value_type: 'f32', label: '目标速度', required: false, description: '0 停止。' },
    ],
    outputs: [{ name: 'done', channel: 'event', value_type: 'void', label: '完成', description: '完成。' }],
    props: [{ name: 'scale', kind: 'number', label: '缩放', default: 1.0 }],
    port_policy: 'fixed',
    binding_contract: {
      run_required: true,
      init_optional: true,
      stop_optional: true,
      context_allowed: true,
      run_returns: ['void', 'status'],
      max_params: 16,
    },
  };
  const saved = await rpc('component.save', { path: projectPath, descriptor });
  assert.equal(saved.error, undefined, JSON.stringify(saved.error));
  assert.ok(saved.result.components.some((item) => item.id === 'project.motor' && item.builtin === false));

  const rejected = await rpc('component.save', {
    path: projectPath,
    descriptor: { ...descriptor, id: 'module', label: '覆盖模块' },
  });
  assert.equal(rejected.error.code, 'BAD_PARAMS');

  const deleted = await rpc('component.delete', { path: projectPath, id: 'project.motor' });
  assert.equal(deleted.error, undefined, JSON.stringify(deleted.error));
  assert.ok(deleted.result.components.every((item) => item.id !== 'project.motor'));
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
