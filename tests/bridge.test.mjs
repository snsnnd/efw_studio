// node --test：对真实 stdio 服务做往返——起 Vite 开发桥（桥再 spawn `uv run python -m efw_studio.server`），
// 走 HTTP /rpc 与 SSE /events 验证协议、冲突保护与错误码。
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'vite';
import { efwBridge } from '../tools/bridge.mjs';

const work = mkdtempSync(join(tmpdir(), 'efw-bridge-'));
const projectPath = join(work, 'blink_demo');
let server = null;
let base = '';

before(async () => {
  server = await createServer({
    configFile: false,
    root: process.cwd(),
    logLevel: 'silent',
    plugins: [efwBridge()],
    optimizeDeps: { disabled: true },
    server: { middlewareMode: false, port: 0, strictPort: false, watch: null, hmr: false },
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

test('project.create → open → analyze 往返', async () => {
  const created = await rpc('project.create', { path: projectPath, name: 'blink_demo' });
  assert.equal(created.error, undefined);
  assert.equal(created.result.name, 'blink_demo');
  assert.deepEqual(created.result.files, []);
  assert.ok(readFileSync(join(projectPath, 'efw.json'), 'utf8').includes('"version": 1'));
  assert.ok(existsSync(join(projectPath, 'src')));
  assert.ok(existsSync(join(projectPath, 'board')));

  const opened = await rpc('project.open', { path: projectPath });
  assert.equal(opened.result.path, projectPath);
  assert.equal(opened.result.revision.length, 12);

  const info = await rpc('project.analyze', { path: projectPath, model: opened.result.model });
  assert.equal(info.result.ok, true);
  assert.deepEqual(info.result.diagnostics, []);
  assert.equal(info.result.hash.length, 12);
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

test('analyze 标记坏模型', async () => {
  const info = await rpc('project.analyze', { path: projectPath, model: { version: 2, name: 'Bad' } });
  assert.equal(info.result.ok, false);
  assert.deepEqual(info.result.diagnostics.map((d) => d.at), ['efw.json/version', 'efw.json/name']);
});

test('analyze 标记缺失实现的声明（带 file/line 跳转坐标）', async () => {
  const opened = await rpc('project.open', { path: projectPath });
  await rpc('file.write', { path: projectPath, name: 'src/broken.h', content: '#ifndef B_H\n#define B_H\nvoid missing_fn(void);\n#endif\n', rev: '' });
  const info = await rpc('project.analyze', { path: projectPath, model: opened.result.model });
  const d = info.result.diagnostics.find((x) => x.file === 'src/broken.h');
  assert.ok(d, '应有缺失实现的诊断');
  assert.equal(d.level, 'error');
  assert.equal(d.line, 3);
  assert.equal(d.at, 'src/broken.h:3');
  assert.match(d.message, /missing_fn/);
});

test('project.search 全项目搜索（含 efw.json）', async () => {
  const res = await rpc('project.search', { path: projectPath, query: 'missing_fn' });
  assert.equal(res.error, undefined);
  const f = res.result.files.find((x) => x.name === 'src/broken.h');
  assert.ok(f, '应命中 src/broken.h');
  assert.equal(f.matches[0].line, 3);
  assert.equal(f.matches[0].len, 'missing_fn'.length);
});

test('generate.preview → commit → build.run 事件流（SSE 实时收到构建日志）', async () => {
  // 订阅 /events
  const sse = await fetch(`${base}/events`);
  const reader = sse.body.getReader();
  const events = [];
  const decoder = new TextDecoder();
  const readLoop = (async () => {
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        for (const line of decoder.decode(value).split('\n')) {
          if (line.startsWith('data: ')) events.push(JSON.parse(line.slice(6)));
        }
      }
    } catch { /* 连接被关闭 */ }
  })();

  try {
    await rpc('file.write', { path: projectPath, name: 'src/app.h', content: 'void app_tick(void);\n', rev: '' });
    // 提供实现，否则链接必然失败（声明无实现是合法的中间状态，但构建不过）
    await rpc('file.write', { path: projectPath, name: 'src/tick.c', content: '#include "app.h"\n\nvoid app_tick(void) {\n}\n', rev: '' });
    const preview = await rpc('generate.preview', { path: projectPath });
    assert.equal(preview.error, undefined);
    const committed = await rpc('generate.commit', { path: projectPath, token: preview.result.token });
    assert.deepEqual(committed.result.files, ['generated/main.c', 'generated/CMakeLists.txt']);

    const opened = await rpc('project.open', { path: projectPath });
    assert.ok(opened.result.generated.includes('generated/main.c'));

    const started = await rpc('build.run', { path: projectPath });
    assert.equal(started.error, undefined, started.error?.message);
    const sid = started.result.session;
    // 等构建完成事件
    for (let i = 0; i < 600 && !events.some((e) => e.event === 'build.done' && e.session === sid); i++) {
      await new Promise((r) => setTimeout(r, 100));
    }
    const kinds = events.filter((e) => e.session === sid).map((e) => e.event);
    assert.ok(kinds.includes('build.start'), `应有 build.start，实际：${kinds}`);
    assert.ok(kinds.includes('build.log'), `应有 build.log，实际：${kinds}`);
    const done = events.find((e) => e.event === 'build.done' && e.session === sid);
    assert.ok(done?.ok, '构建应成功');
  } finally {
    await reader.cancel().catch(() => {});
    await readLoop.catch(() => {});
  }
});

test('未知方法 → BAD_METHOD；坏 JSON → 400', async () => {
  const unknown = await rpc('debug.start', {});
  assert.equal(unknown.error.code, 'BAD_METHOD');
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
