// Session 层不依赖 DOM：验证文件草稿 owner、build event 过滤和生命周期。
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server = null;
let TextDocuments = null;
let isReadOnlyDocument = null;
let BuildSession = null;

before(async () => {
  server = await createServer({
    configFile: false,
    root: process.cwd(),
    logLevel: 'silent',
    appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
  });
  ({ TextDocuments, isReadOnlyDocument } = await server.ssrLoadModule('/ui/sessions/TextDocuments.tsx'));
  ({ BuildSession } = await server.ssrLoadModule('/ui/sessions/BuildSession.tsx'));
});

after(async () => {
  if (server) await server.close();
});

test('TextDocuments 只拥有源码草稿和串行 file.write', async () => {
  const writes = [];
  const logs = [];
  const docs = new TextDocuments({
    path: 'demo', files: ['src/app.c'], directories: ['src'],
    api: {
      read: async () => ({ name: 'src/app.c', content: 'int main;\n', revision: 'r1' }),
      write: async (path, name, content, revision) => {
        writes.push({ path, name, content, revision });
        return { name, content, revision: 'r2' };
      },
    },
    onLog: (message, error) => logs.push({ message, error }),
  });

  assert.equal(await docs.open('src/app.c'), true);
  docs.patch('src/app.c', { content: 'int main(void) {}\n', dirty: true });
  await docs.save('src/app.c');
  assert.deepEqual(writes, [{ path: 'demo', name: 'src/app.c', content: 'int main(void) {}\n', revision: 'r1' }]);
  assert.equal(docs.getSnapshot().drafts['src/app.c'].dirty, false);
  assert.match(logs.at(-1).message, /已保存/);
  docs.create('src/new.c', '/* draft */\n');
  assert.deepEqual(docs.getSnapshot().tabs, ['src/app.c', 'src/new.c']);
  docs.close('src/new.c');
  assert.deepEqual(docs.getSnapshot().tabs, ['src/app.c']);
  docs.dispose();
});

test('TextDocuments 丢弃跨 project epoch 的延迟写入响应', async () => {
  let release;
  let writeStarted;
  const writeGate = new Promise((resolve) => { release = resolve; });
  const started = new Promise((resolve) => { writeStarted = resolve; });
  const logs = [];
  const docs = new TextDocuments({
    path: 'old-project', files: ['src/app.c'], directories: [],
    api: {
      read: async () => ({ name: 'src/app.c', content: 'old', revision: 'r1' }),
      write: async (...args) => {
        writeStarted(args);
        await writeGate;
        return { name: args[1], content: 'old-saved', revision: 'old-r2' };
      },
    },
    onLog: (message) => logs.push(message),
  });
  await docs.open('src/app.c');
  docs.patch('src/app.c', { content: 'old-draft', dirty: true });
  const save = docs.save('src/app.c');
  await started;
  docs.replaceProject('new-project', ['src/app.c'], []);
  release();
  await save;
  assert.equal(docs.getSnapshot().path, 'new-project');
  assert.deepEqual(docs.getSnapshot().drafts, {});
  assert.equal(logs.some((message) => message.includes('已保存')), false);
  docs.dispose();
});

test('TextDocuments dispose 后忽略仍在运行的写入', async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const docs = new TextDocuments({
    path: 'demo', files: [], directories: [],
    api: {
      read: async () => ({ name: 'src/app.c', content: 'old', revision: 'r1' }),
      write: async () => { await gate; return { name: 'src/app.c', content: 'saved', revision: 'r2' }; },
    },
  });
  await docs.open('src/app.c');
  docs.patch('src/app.c', { content: 'draft', dirty: true });
  const save = docs.save('src/app.c');
  docs.dispose();
  release();
  await save;
  assert.equal(docs.getSnapshot().drafts['src/app.c'].dirty, true);
});


test('TextDocuments 保存冲突保留草稿并可重新载入磁盘版本', async () => {
  const { RpcError } = await server.ssrLoadModule('/ui/rpc.ts');
  const reads = [];
  const docs = new TextDocuments({
    path: 'demo', files: ['src/app.c'], directories: [],
    api: {
      read: async (_path, name) => {
        reads.push(name);
        return { name, content: reads.length > 1 ? 'disk-version\n' : 'old\n', revision: reads.length > 1 ? 'r2' : 'r1' };
      },
      write: async () => { throw new RpcError('CONFLICT', '文件已被外部修改'); },
    },
  });
  await docs.open('src/app.c');
  docs.patch('src/app.c', { content: 'local-draft\n', dirty: true });
  await docs.save('src/app.c');
  assert.deepEqual(docs.getSnapshot().conflict, { name: 'src/app.c', message: '文件已被外部修改' });
  assert.equal(docs.getSnapshot().drafts['src/app.c'].dirty, true);
  assert.equal(docs.getSnapshot().drafts['src/app.c'].content, 'local-draft\n');

  await docs.reloadConflict();
  assert.equal(docs.getSnapshot().conflict, null);
  assert.equal(docs.getSnapshot().drafts['src/app.c'].content, 'disk-version\n');
  assert.equal(docs.getSnapshot().drafts['src/app.c'].rev, 'r2');
  assert.equal(docs.getSnapshot().drafts['src/app.c'].dirty, false);
  docs.dispose();
});

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

async function conflictedDocuments() {
  const { RpcError } = await server.ssrLoadModule('/ui/rpc.ts');
  const reads = [];
  const logs = [];
  let opened = false;
  const docs = new TextDocuments({
    path: 'demo', files: ['src/app.c'], directories: [],
    api: {
      read: async (_path, name) => {
        if (!opened) {
          opened = true;
          return { name, content: 'old', revision: 'r1' };
        }
        const pending = deferred();
        reads.push(pending);
        return pending.promise;
      },
      write: async () => { throw new RpcError('CONFLICT', 'external change'); },
    },
    onLog: (message, error) => logs.push({ message, error }),
  });
  await docs.open('src/app.c');
  docs.patch('src/app.c', { content: 'local draft', dirty: true });
  await docs.save('src/app.c');
  return { docs, reads, logs };
}

const diskDocument = { name: 'src/app.c', content: 'disk version', revision: 'r2' };
const reloadInvalidations = {
  edit: async (docs) => docs.patch('src/app.c', { content: 'newer local edit', dirty: true }),
  dismissal: async (docs) => docs.dismissConflict(),
  close: async (docs) => {
    docs.close('src/app.c');
    assert.equal(docs.getSnapshot().conflict, null);
  },
  'close and reopen': async (docs, reads) => {
    docs.close('src/app.c');
    assert.equal(docs.getSnapshot().conflict, null);
    const reopen = docs.open('src/app.c');
    reads.at(-1).resolve({ ...diskDocument, content: 'reopened version', revision: 'r3' });
    assert.equal(await reopen, true);
  },
  'new same-file conflict': async (docs) => {
    const oldConflict = docs.getSnapshot().conflict;
    const oldDraft = docs.getSnapshot().drafts['src/app.c'];
    await docs.save('src/app.c');
    assert.deepEqual(docs.getSnapshot().conflict, oldConflict);
    assert.notEqual(docs.getSnapshot().conflict, oldConflict);
    assert.equal(docs.getSnapshot().drafts['src/app.c'], oldDraft);
  },
  'project switch': async (docs) => docs.replaceProject('other', [], []),
  'project switch back': async (docs) => {
    docs.replaceProject('other', [], []);
    docs.replaceProject('demo', ['src/app.c'], []);
  },
  dispose: async (docs) => docs.dispose(),
};

for (const [reason, invalidate] of Object.entries(reloadInvalidations)) {
  for (const outcome of ['success', 'error']) {
    test(`TextDocuments ignores reload ${outcome} after ${reason}`, async () => {
      const { docs, reads, logs } = await conflictedDocuments();
      try {
        const reload = docs.reloadConflict();
        const pending = reads[0];
        await invalidate(docs, reads);
        const state = docs.getSnapshot();
        const logCount = logs.length;
        if (outcome === 'success') pending.resolve(diskDocument);
        else pending.reject(new Error('stale read failure'));
        await reload;
        assert.equal(docs.getSnapshot(), state, 'stale completion must not publish or replace drafts');
        assert.equal(logs.length, logCount, 'stale completion must not log');
      } finally {
        docs.dispose();
      }
    });
  }
}

for (const olderOutcome of ['success', 'error']) {
  for (const latestOutcome of ['success', 'error']) {
    for (const first of ['older', 'latest']) {
      test(`TextDocuments latest reload wins (${olderOutcome}/${latestOutcome}, ${first} settles first)`, async () => {
        const { docs, reads, logs } = await conflictedDocuments();
        try {
          const older = docs.reloadConflict();
          const latest = docs.reloadConflict();
          const before = docs.getSnapshot();
          const logCount = logs.length;
          const settle = async (index, outcome, reload) => {
            if (outcome === 'success') reads[index].resolve({ ...diskDocument, content: index ? 'latest disk' : 'older disk' });
            else reads[index].reject(new Error(index ? 'latest failure' : 'older failure'));
            await reload;
          };
          if (first === 'older') {
            await settle(0, olderOutcome, older);
            assert.equal(docs.getSnapshot(), before);
            assert.equal(logs.length, logCount);
            await settle(1, latestOutcome, latest);
          } else {
            await settle(1, latestOutcome, latest);
            const state = docs.getSnapshot();
            await settle(0, olderOutcome, older);
            assert.equal(docs.getSnapshot(), state);
          }
          assert.equal(logs.length, logCount + 1);
          if (latestOutcome === 'success') {
            assert.equal(docs.getSnapshot().drafts['src/app.c'].content, 'latest disk');
            assert.equal(docs.getSnapshot().drafts['src/app.c'].dirty, false);
            assert.equal(docs.getSnapshot().conflict, null);
            assert.match(logs.at(-1).message, /已从磁盘重新载入/);
          } else {
            assert.equal(docs.getSnapshot(), before);
            assert.match(logs.at(-1).message, /重新载入失败.*latest failure/);
            assert.equal(logs.at(-1).error, true);
          }
        } finally {
          docs.dispose();
        }
      });
    }
  }
}

test('TextDocuments read-only aliases cannot create, patch or save blueprint/generated documents', async () => {
  const names = [
    'efw.json', 'layout.json', 'EFW.JSON', 'LAYOUT.JSON',
    './efw.json', '.\\layout.json', 'src/../efw.json', 'src\\..\\LAYOUT.JSON',
    './src/.././layout.json', 'generated/app.c', 'GENERATED/APP.C', 'generated\\app.c',
    '.\\Generated\\nested\\app.c', 'src/../generated/app.c',
    'src\\..\\GENERATED\\nested\\..\\app.c', './generated//nested/./app.c',
    'generated/../efw.json', 'generated/nested/../../layout.json',
  ];
  const writes = [];
  const docs = new TextDocuments({
    path: 'demo', files: names, directories: [],
    api: {
      read: async (_path, name) => ({ name, content: 'disk', revision: 'r1' }),
      write: async (...args) => { writes.push(args); return { content: args[2], revision: 'r2' }; },
    },
  });
  try {
    for (const name of names) {
      assert.equal(isReadOnlyDocument(name), true, name);
      const before = docs.getSnapshot();
      docs.create(name, 'new draft');
      assert.equal(docs.getSnapshot(), before, name);
      await docs.save(name);
      assert.equal(await docs.open(name), true, 'read-only documents remain inspectable');
      const opened = docs.getSnapshot();
      docs.patch(name, { content: 'changed', dirty: true, rev: 'other' });
      assert.equal(docs.getSnapshot(), opened, name);
      assert.deepEqual(opened.drafts[name], { content: 'disk', rev: 'r1', dirty: false });
      docs.create(name, 'replacement');
      assert.equal(docs.getSnapshot(), opened, name);
      await docs.save(name);
      // Exercise saveAll defensively with a pre-existing dirty snapshot as well.
      opened.drafts[name] = { ...opened.drafts[name], dirty: true };
    }
    await docs.saveAll();
    assert.deepEqual(writes, []);
  } finally {
    docs.dispose();
  }
});

test('TextDocuments permits imported source roots and nested non-root JSON names', async () => {
  const names = ['vendor/driver.c', 'imported\\lib\\port.c', 'lib/efw.json', 'config/layout.json', 'generated-extra/app.c'];
  const writes = [];
  const docs = new TextDocuments({
    path: 'demo', files: names, directories: [],
    api: {
      read: async (_path, name) => ({ name, content: 'disk', revision: 'r1' }),
      write: async (_path, name, content, revision) => {
        writes.push({ name, content, revision });
        return { name, content, revision: 'r2' };
      },
    },
  });
  try {
    for (const name of names) {
      assert.equal(isReadOnlyDocument(name), false, name);
      await docs.open(name);
      docs.patch(name, { content: 'source edit', dirty: true });
    }
    docs.create('external/new.c', 'new source');
    await docs.saveAll();
    assert.deepEqual(writes, [
      ...names.map((name) => ({ name, content: 'source edit', revision: 'r1' })),
      { name: 'external/new.c', content: 'new source', revision: '' },
    ]);
    assert.ok(Object.values(docs.getSnapshot().drafts).every((draft) => !draft.dirty));
  } finally {
    docs.dispose();
  }
});

test('TextDocuments 忽略或非冲突错误不会产生冲突状态', async () => {
  const { RpcError } = await server.ssrLoadModule('/ui/rpc.ts');
  const docs = new TextDocuments({
    path: 'demo', files: ['src/app.c'], directories: [],
    api: {
      read: async () => ({ name: 'src/app.c', content: 'old\n', revision: 'r1' }),
      write: async () => { throw new RpcError('TOOLING', '工具链不可用'); },
    },
  });
  await docs.open('src/app.c');
  docs.patch('src/app.c', { content: 'draft\n', dirty: true });
  await docs.save('src/app.c');
  assert.equal(docs.getSnapshot().conflict, null);
  assert.equal(docs.getSnapshot().drafts['src/app.c'].dirty, true);
  docs.dispose();
});

test('BuildSession 只接受当前工程和构建会话事件', async () => {
  let listener = null;
  const logs = [];
  const api = {
    doctor: async () => ({
      ok: true,
      platform: { kind: 'host', backend: 'host_cmake' },
      target: { providers: { build: { id: 'host_cmake', status: 'implemented', operations: ['build', 'run'] } } },
      tools: {}, checks: [], diagnostics: [],
    }),
    run: async () => ({ session: 's1' }),
    onEvent: (fn) => { listener = fn; return () => { listener = null; }; },
  };
  const session = new BuildSession({ path: 'D:/demo', api, onLog: (message) => logs.push(message) });
  await session.run();
  assert.equal(session.getSnapshot().session, 's1');
  listener({ event: 'build.start', path: 'D:/other', session: 'other' });
  assert.equal(session.getSnapshot().session, 's1');
  listener({ event: 'build.start', path: 'd:/DEMO/', session: 's1' });
  listener({
    event: 'build.diagnostics', session: 's1',
    diagnostics: [{ file: 'src/app.c', line: 4, column: 1, severity: 'error', message: 'bad', code: 'E1', source: 'cc', raw: 'bad' }],
    summary: { errors: 1, warnings: 0 },
  });
  assert.equal(session.getSnapshot().diagnostics[0].file, 'src/app.c');
  listener({ event: 'build.audit', session: 's1', status: 'candidate', release_eligible: false, audit: { status: 'candidate' } });
  assert.equal(session.getSnapshot().releaseEligible, false);
  assert.equal(session.getSnapshot().audit.status, 'candidate');
  listener({ event: 'build.stage', session: 's1', stage: 'compile' });
  assert.equal(session.getSnapshot().stage, 'compile');
  listener({ event: 'build.done', session: 's1', code: 1, ok: false, duration_ms: 3, diagnostics: [] });
  assert.equal(session.getSnapshot().running, false);
  assert.equal(session.getSnapshot().session, null);
  assert.equal(session.getSnapshot().stage, null);
  assert.equal(session.getSnapshot().startedAt, null);
  listener({ event: 'build.stage', session: 's1', stage: 'late' });
  assert.equal(session.getSnapshot().stage, null);
  assert.ok(logs.some((message) => message.includes('构建诊断')));
  session.dispose();
});

test('BuildSession 保留当前构建的 Artifact 证据并忽略其他会话', async () => {
  let listener = null;
  const session = new BuildSession({
    path: 'D:/demo',
    api: {
      doctor: async () => ({
        ok: true,
        platform: { kind: 'host', backend: 'host_cmake' },
        target: { providers: { build: { id: 'host_cmake', status: 'implemented', operations: ['build', 'run'] } } },
        tools: {}, checks: [], diagnostics: [],
      }),
      run: async () => ({ session: 's-artifact' }),
      onEvent: (fn) => { listener = fn; return () => { listener = null; }; },
    },
  });
  await session.run();
  listener({ event: 'build.diagnostics', session: 'other', artifacts: [{ name: 'other.elf', kind: 'elf', paths: ['other.elf'] }] });
  assert.deepEqual(session.getSnapshot().artifacts, []);
  listener({
    event: 'build.diagnostics',
    session: 's-artifact',
    artifacts: [
      { name: 'firmware.elf', kind: 'elf', role: 'debug', format: 'elf', paths: ['build/firmware.elf'], required: true, metadata: { size: 128, sha256: 'abc123' } },
      { name: 'malformed', kind: 'bin', paths: [] },
    ],
  });
  assert.equal(session.getSnapshot().artifacts.length, 1);
  assert.equal(session.getSnapshot().artifacts[0].metadata.sha256, 'abc123');
  listener({ event: 'build.done', session: 's-artifact', ok: true, code: 0, artifacts: session.getSnapshot().artifacts });
  assert.equal(session.getSnapshot().running, false);
  assert.equal(session.getSnapshot().session, null);
  assert.equal(session.getSnapshot().artifacts[0].name, 'firmware.elf');
  listener({ event: 'build.artifact-error', session: 's-artifact', message: 'late error' });
  assert.equal(session.getSnapshot().artifactError, null);
  session.dispose();
});
test('BuildSession reset 后忽略延迟 doctor 结果', async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  let runCalls = 0;
  const session = new BuildSession({
    path: 'C:/Demo/',
    api: {
      doctor: async () => {
        await gate;
        return {
          ok: true, platform: { kind: 'host', backend: 'host_cmake' },
          target: { providers: { build: { id: 'host_cmake', status: 'implemented', operations: ['build', 'run'] } } },
          tools: {}, checks: [], diagnostics: [],
        };
      },
      run: async () => { runCalls += 1; return { session: 'late' }; },
      onEvent: () => () => {},
    },
  });
  const run = session.run();
  session.reset();
  release();
  await run;
  assert.equal(runCalls, 0);
  assert.deepEqual(session.getSnapshot().diagnostics, []);
  assert.equal(session.getSnapshot().session, null);
  session.dispose();
});
