import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server;
let BlueprintSession;
let createBlueprintApi;

before(async () => {
  server = await createServer({
    configFile: false, root: process.cwd(), logLevel: 'silent', appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
  });
  ({ BlueprintSession } = await server.ssrLoadModule('/ui/sessions/BlueprintSession.ts'));
  ({ createBlueprintApi } = await server.ssrLoadModule('/ui/api/blueprintApi.ts'));
});

after(async () => { await server?.close(); });

const layout = { version: 1, nodes: {}, views: {} };
const model = (name) => ({ version: 2, name, components: [], links: [] });
const flush = () => new Promise((resolve) => setImmediate(resolve));
const checkResult = (name = 'ok') => ({
  api_version: 2, ok: true, input_fingerprint: name,
  semantic_hash: `semantic-${name}`, request_hash: `request-${name}`,
  diagnostics: [], resolved: { nodes: [] }, plan: { task_order: [] },
});

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function fixture(t, overrides = {}, initialModel = model('one')) {
  const calls = { save: [], resolve: [], check: [], preview: [], commit: [], connection: [] };
  const saved = [];
  const api = {
    save: async (request) => {
      calls.save.push(request);
      return { saved: true, operation_id: request.operation_id, revisions: { 'efw.json': `m${calls.save.length + 1}`, 'layout.json': `l${calls.save.length + 1}` } };
    },
    resolve: async (path, draft) => {
      calls.resolve.push({ path, model: draft });
      return { api_version: 2, resolved: { nodes: [{ id: draft.name, inputs: [], outputs: [] }] }, issues: [] };
    },
    check: async (path) => { calls.check.push(path); return checkResult(); },
    preview: async (path) => { calls.preview.push(path); return { ok: true, token: 'token', files: [], diagnostics: [] }; },
    commit: async (path, token) => { calls.commit.push({ path, token }); return { ok: true, token, files: [], generated: [], diagnostics: [] }; },
    connectionCheck: async (request) => {
      calls.connection.push(request);
      return { ok: true, channel: 'event', link: {}, from: null, to: null, diagnostics: [] };
    },
    ...overrides,
  };
  const session = new BlueprintSession({
    path: 'demo', model: initialModel, layout, modelRevision: 'm1', layoutRevision: 'l1', api,
    onSaved: (value) => saved.push(value),
  });
  t.after(() => session.dispose());
  return { session, api, calls, saved };
}

function clock(t) {
  t.mock.timers.enable({ apis: ['setTimeout'] });
}

async function tick(t, milliseconds) {
  t.mock.timers.tick(milliseconds);
  await flush();
}

test('BlueprintApi resolve is a read-only draft RPC and save has no analysis contract', async () => {
  const calls = [];
  const api = createBlueprintApi(async (method, params) => { calls.push({ method, params }); return {}; });
  const draft = model('draft');
  await api.resolve('demo', draft);
  await api.save({ path: 'demo', operation_id: 'save-1', model: draft, revisions: { model: 'm1' } });
  assert.deepEqual(calls.map((item) => item.method), ['blueprint.resolve', 'blueprint.save']);
  assert.equal(calls[0].params.model, draft);
});

test('display label edits save without invalidating ports or checks', async (t) => {
  const initial = { version: 2, name: 'labels', components: [{ id: 'm', type: 'module' }], links: [] };
  const { session, calls } = fixture(t, {}, initial);
  await session.runCheck();
  assert.notEqual(session.getSnapshot().checked, null);
  assert.equal(session.getSnapshot().checkStale, false);
  const labeled = {
    ...initial,
    components: [{ id: 'm', type: 'module', label: '主模块' }],
  };
  session.apply({ model: labeled, layout });
  assert.notEqual(session.getSnapshot().checked, null);
  assert.equal(session.getSnapshot().checkStale, false);
  assert.deepEqual(calls.resolve, []);
  assert.equal(await session.flushSave(), true);
  assert.equal(calls.save.at(-1).model.components[0].label, '主模块');
  assert.equal(session.getSnapshot().dirty, false);
});

test('opening metadata resolves ports without running a complete check', async (t) => {
  const { session, calls } = fixture(t);
  assert.equal(session.getSnapshot().checked, null);
  await session.resolveEditor();
  assert.equal(session.getSnapshot().editorResolved.nodes[0].id, 'one');
  assert.equal(session.getSnapshot().resolving, false);
  assert.deepEqual(calls.check, []);
  assert.deepEqual(calls.save, []);
});

test('continuous edits are coalesced after a one-second pause without automatic checking', async (t) => {
  clock(t);
  const { session, calls } = fixture(t);
  session.apply({ model: model('two'), layout });
  await tick(t, 800);
  session.apply({ model: model('three'), layout });
  await tick(t, 999);
  assert.equal(calls.save.length, 0);
  assert.equal(session.getSnapshot().dirty, true);
  await tick(t, 1);
  assert.equal(calls.save.length, 1);
  assert.equal(calls.save[0].model.name, 'three');
  assert.equal(session.getSnapshot().dirty, false);
  assert.equal(session.getSnapshot().checked, null);
  assert.equal(session.getSnapshot().message, '');
  assert.deepEqual(calls.check, []);
});

test('a continuous edit stream is persisted within the five-second maximum wait', async (t) => {
  clock(t);
  const { session, calls } = fixture(t);
  session.apply({ model: model('start'), layout });
  for (let index = 0; index < 5; index += 1) {
    await tick(t, 900);
    session.apply({ model: model(`edit-${index}`), layout });
  }
  await tick(t, 499);
  assert.equal(calls.save.length, 0);
  await tick(t, 1);
  assert.equal(calls.save.length, 1);
  assert.equal(calls.save[0].model.name, 'edit-4');
  assert.equal(session.getSnapshot().dirty, false);
});

test('in-flight saves remain editable and pending snapshots preserve their captured sequence', async (t) => {
  clock(t);
  const first = deferred();
  const pending = deferred();
  const requests = [];
  const { session, saved } = fixture(t, {
    save: async (request) => {
      requests.push(request);
      const index = requests.length;
      if (index === 1) await first.promise;
      if (index === 2) await pending.promise;
      return { saved: true, operation_id: request.operation_id, revisions: { 'efw.json': `m${index + 1}`, 'layout.json': `l${index + 1}` } };
    },
  });
  session.apply({ model: model('two'), layout });
  await tick(t, 1000);
  assert.equal(session.getSnapshot().saving, true);
  session.apply({ model: model('superseded'), layout });
  session.apply({ model: model('three'), layout });
  await tick(t, 1000);
  const latest = { model: model('four'), layout };
  session.apply(latest, { persist: false });
  assert.equal(session.getSnapshot().model, latest.model);
  assert.equal(requests.length, 1);
  first.resolve();
  await flush();
  assert.equal(requests.length, 2);
  assert.equal(requests[1].model.name, 'three');
  assert.deepEqual(requests[1].revisions, { model: 'm2', layout: 'l2' });
  pending.resolve();
  await flush();
  assert.equal(session.getSnapshot().dirty, true);
  assert.equal(session.getSnapshot().saving, false);
  assert.equal(saved.length, 0);
  assert.equal(await session.flushSave(), true);
  assert.equal(requests.length, 3);
  assert.equal(requests[2].model, latest.model);
  assert.equal(session.getSnapshot().dirty, false);
  assert.equal(saved.length, 1);
  assert.equal(Object.hasOwn(saved[0], 'analysis'), false);
});

test('same revisions and successful save echoes preserve undo and redo history', async (t) => {
  const { session, calls } = fixture(t);
  session.apply({ model: model('two'), layout });
  const draft = session.getSnapshot();
  assert.equal(session.updateExternal({ path: 'demo', model: model('one'), layout: structuredClone(layout), modelRevision: 'm1', layoutRevision: 'l1' }), false);
  assert.equal(session.getSnapshot(), draft);
  assert.equal(await session.flushSave(), true);
  const clean = session.getSnapshot();
  assert.equal(session.updateExternal({ path: 'demo', model: model('two'), layout: structuredClone(layout), modelRevision: 'm2', layoutRevision: 'l2' }), false);
  assert.equal(session.getSnapshot(), clean);
  assert.equal(session.getSnapshot().canUndo, true);
  session.undo();
  assert.equal(session.getSnapshot().model.name, 'one');
  assert.equal(session.getSnapshot().canRedo, true);
  assert.equal(await session.flushSave(), true);
  session.redo();
  assert.equal(session.getSnapshot().model.name, 'two');
  assert.equal(await session.flushSave(), true);
  assert.equal(calls.save.length, 3);
});

test('failed saves pause background retries and replay the exact operation before newer drafts', async (t) => {
  clock(t);
  let fail = true;
  const requests = [];
  const { session, calls } = fixture(t, {
    save: async (request) => {
      requests.push(request);
      if (fail) throw new Error('response lost');
      return { saved: true, operation_id: request.operation_id, revisions: { 'efw.json': `m${requests.length}`, 'layout.json': `l${requests.length}` } };
    },
  });
  session.apply({ model: model('first'), layout });
  await tick(t, 1000);
  assert.match(session.getSnapshot().saveError, /response lost/);
  assert.equal(session.getSnapshot().canUndo, true);
  session.apply({ model: model('latest'), layout });
  await tick(t, 6000);
  assert.equal(requests.length, 1);
  assert.equal(await session.flushSave(), false);
  await session.runCheck();
  assert.deepEqual(calls.check, []);
  fail = false;
  await session.persist({ model: session.modelRef.current, layout: session.layoutRef.current });
  assert.equal(requests.length, 3);
  assert.equal(requests[1], requests[0]);
  assert.equal(requests[2].model.name, 'latest');
  assert.notEqual(requests[2].operation_id, requests[0].operation_id);
  assert.deepEqual(requests[2].revisions, { model: 'm2', layout: 'l2' });
  assert.equal(session.getSnapshot().dirty, false);
  assert.equal(session.getSnapshot().saveError, '');
});

test('manual check flushes the latest draft first and is the only source of checked status', async (t) => {
  const order = [];
  const { session } = fixture(t, {
    save: async (request) => { order.push(`save:${request.model.name}`); return { saved: true, operation_id: request.operation_id, revisions: { 'efw.json': 'm2', 'layout.json': 'l2' } }; },
    check: async () => { order.push('check'); return checkResult('manual'); },
  });
  session.apply({ model: model('draft'), layout });
  assert.equal(session.getSnapshot().checked, null);
  await session.runCheck();
  assert.deepEqual(order, ['save:draft', 'check']);
  assert.equal(session.getSnapshot().checked.input_fingerprint, 'manual');
  assert.equal(session.getSnapshot().checkStale, false);
  assert.equal(session.getSnapshot().dirty, false);
});

test('semantic edits while a manual command flushes abort the command rather than checking an old disk draft', async (t) => {
  const gate = deferred();
  const { session, calls } = fixture(t, {
    save: async (request) => { await gate.promise; return { saved: true, operation_id: request.operation_id, revisions: { 'efw.json': 'm2', 'layout.json': 'l2' } }; },
  });
  session.apply({ model: model('saving'), layout });
  const checking = session.runCheck();
  await flush();
  session.apply({ model: model('newer'), layout });
  gate.resolve();
  await checking;
  assert.deepEqual(calls.check, []);
  assert.equal(session.getSnapshot().model.name, 'newer');
  assert.equal(session.getSnapshot().dirty, true);
  assert.equal(session.getSnapshot().busy, false);
  assert.match(session.getSnapshot().workflowMessage, /重新执行/);
});

test('semantic edits discard a delayed complete-check response', async (t) => {
  const gate = deferred();
  const { session } = fixture(t, { check: async () => { await gate.promise; return checkResult('old'); } });
  const checking = session.runCheck();
  await flush();
  session.apply({ model: model('changed'), layout }, { persist: false });
  gate.resolve();
  await checking;
  assert.equal(session.getSnapshot().checked, null);
  assert.equal(session.getSnapshot().preview, null);
  assert.equal(session.getSnapshot().busy, false);
});

test('layout changes and save acknowledgements do not invalidate ports, checks, or preview tokens', async (t) => {
  const { session, calls } = fixture(t);
  await session.resolveEditor();
  await session.runCheck();
  await session.runPreview();
  const checked = session.getSnapshot().checked;
  const ports = session.getSnapshot().editorResolved;
  const preview = session.getSnapshot().preview;
  session.apply({ model: session.modelRef.current, layout: { ...layout, nodes: { one: { x: 100, y: 200 } } } });
  assert.equal(session.getSnapshot().checkStale, false);
  assert.equal(await session.flushSave(), true);
  assert.equal(session.getSnapshot().checked, checked);
  assert.equal(session.getSnapshot().editorResolved, ports);
  assert.equal(session.getSnapshot().preview, preview);
  assert.equal(calls.resolve.length, 1);
  assert.equal(calls.check.length, 1);
  assert.ok(await session.runCommit());
});

test('a layout edit does not discard an in-flight manual check', async (t) => {
  const gate = deferred();
  const { session } = fixture(t, { check: async () => { await gate.promise; return checkResult('current'); } });
  const checking = session.runCheck();
  await flush();
  session.setLayoutLive({ ...layout, nodes: { one: { x: 1, y: 2 } } });
  gate.resolve();
  await checking;
  assert.equal(session.getSnapshot().checked.input_fingerprint, 'current');
  assert.equal(session.getSnapshot().checkStale, false);
});

test('semantic and source edits mark old results stale without automatically checking', async (t) => {
  clock(t);
  const { session, calls } = fixture(t);
  await session.resolveEditor();
  await session.runCheck();
  await session.runPreview();
  await session.runCommit();
  const old = session.getSnapshot().checked;
  session.apply({ model: model('unfinished'), layout });
  assert.equal(session.getSnapshot().checked, old);
  assert.equal(session.getSnapshot().checkStale, true);
  assert.equal(session.getSnapshot().preview, null);
  assert.equal(session.getSnapshot().commit, null);
  assert.equal(await session.runPreview(), null);
  assert.equal(await session.runCommit(), null);
  await tick(t, 1000);
  assert.equal(calls.check.length, 1);
  assert.equal(calls.resolve.length, 2);
  await session.runCheck();
  assert.equal(session.getSnapshot().checkStale, false);
  session.refreshSources();
  await tick(t, 1000);
  assert.equal(session.getSnapshot().checkStale, true);
  assert.equal(calls.check.length, 2);
  assert.equal(calls.resolve.length, 2);
});

test('a clean external layout replacement resets history but keeps semantic results fresh', async (t) => {
  const { session, calls } = fixture(t);
  session.apply({ model: model('two'), layout });
  await session.flushSave();
  await session.resolveEditor();
  await session.runCheck();
  await session.runPreview();
  const checked = session.getSnapshot().checked;
  const resolved = session.getSnapshot().editorResolved;
  const preview = session.getSnapshot().preview;
  const external = { path: 'demo', model: model('two'), layout: { ...layout, views: { main: { tx: 1, ty: 2, scale: 2 } } }, modelRevision: 'm2', layoutRevision: 'external-l' };
  assert.equal(session.updateExternal(external), true);
  assert.equal(session.getSnapshot().model, external.model);
  assert.equal(session.getSnapshot().layout, external.layout);
  assert.equal(session.getSnapshot().canUndo, false);
  assert.equal(session.getSnapshot().canRedo, false);
  assert.equal(session.getSnapshot().dirty, false);
  assert.equal(session.getSnapshot().checked, checked);
  assert.equal(session.getSnapshot().editorResolved, resolved);
  assert.equal(session.getSnapshot().preview, preview);
  assert.equal(session.getSnapshot().checkStale, false);
  assert.equal(calls.check.length, 1);
});

test('an external semantic replacement resolves metadata but does not run a complete check', async (t) => {
  clock(t);
  const { session, calls } = fixture(t);
  await session.runCheck();
  assert.equal(session.updateExternal({ path: 'demo', model: model('external'), layout, modelRevision: 'external-m', layoutRevision: 'l1' }), true);
  await tick(t, 150);
  assert.equal(session.getSnapshot().editorResolved.nodes[0].id, 'external');
  assert.equal(session.getSnapshot().checkStale, true);
  assert.equal(calls.check.length, 1);
});

test('dirty external revisions preserve draft/history and reject late save acknowledgements', async (t) => {
  const gate = deferred();
  const requests = [];
  const { session, saved } = fixture(t, {
    save: async (request) => {
      requests.push(request);
      if (requests.length === 1) await gate.promise;
      return { saved: true, operation_id: request.operation_id, revisions: { 'efw.json': 'm3', 'layout.json': 'l3' } };
    },
  });
  session.apply({ model: model('saving'), layout }, { persist: false });
  const saving = session.persist({ model: session.modelRef.current, layout });
  await flush();
  const draft = { model: model('pending'), layout: { ...layout, nodes: { pending: { x: 10, y: 20 } } } };
  session.apply(draft);
  const modelRef = session.modelRef;
  const layoutRef = session.layoutRef;
  assert.equal(session.updateExternal({ path: 'demo', model: model('disk'), layout, modelRevision: 'external-m', layoutRevision: 'external-l' }), false);
  const conflict = session.getSnapshot().saveError;
  assert.notEqual(conflict, '');
  gate.resolve();
  await saving;
  assert.equal(session.modelRef, modelRef);
  assert.equal(session.layoutRef, layoutRef);
  assert.equal(session.getSnapshot().model, draft.model);
  assert.equal(session.getSnapshot().layout, draft.layout);
  assert.equal(session.getSnapshot().dirty, true);
  assert.equal(session.getSnapshot().canUndo, true);
  assert.equal(session.getSnapshot().saveError, conflict);
  assert.equal(saved.length, 0);
  assert.equal(await session.flushSave(), false);
  await session.persist(draft);
  assert.equal(requests.length, 2);
  assert.deepEqual(requests[1].revisions, { model: 'm1', layout: 'l1' });
  assert.equal(saved.length, 1);
  assert.equal(session.getSnapshot().dirty, false);
});

test('only the latest semantic resolve response installs metadata; layout does not invalidate it', async (t) => {
  const old = deferred();
  const { session } = fixture(t, {
    resolve: async (_path, draft) => draft.name === 'one' ? old.promise : { api_version: 2, resolved: { nodes: [{ id: draft.name }] }, issues: [] },
  });
  const resolving = session.resolveEditor();
  session.apply({ model: model('latest'), layout }, { persist: false });
  await session.resolveEditor();
  session.setLayoutLive({ ...layout, nodes: { latest: { x: 30, y: 40 } } });
  old.resolve({ api_version: 2, resolved: { nodes: [{ id: 'old' }] }, issues: [] });
  await resolving;
  assert.equal(session.getSnapshot().editorResolved.nodes[0].id, 'latest');
  assert.equal(session.getSnapshot().resolving, false);
  assert.equal(session.getSnapshot().checked, null);
});

test('metadata failures remain separate from complete-check state and can be retried', async (t) => {
  let fail = true;
  const { session } = fixture(t, {
    resolve: async () => { if (fail) throw new Error('offline'); return { api_version: 2, resolved: { nodes: [] }, issues: [] }; },
  });
  await session.resolveEditor();
  assert.match(session.getSnapshot().resolveError, /offline/);
  assert.equal(session.getSnapshot().checked, null);
  assert.equal(session.getSnapshot().resolving, false);
  fail = false;
  await session.resolveEditor();
  assert.equal(session.getSnapshot().resolveError, '');
});

test('connection checks accept dirty drafts and layout changes but ignore semantic replacements', async (t) => {
  const gates = [deferred(), deferred()];
  let index = 0;
  const result = { ok: true, channel: 'event', link: {}, from: null, to: null, diagnostics: [] };
  const { session } = fixture(t, { connectionCheck: async () => { await gates[index++].promise; return result; } });
  session.apply({ model: model('draft'), layout }, { persist: false });
  const first = session.checkConnection({ path: 'demo', model: session.modelRef.current });
  session.setLayoutLive({ ...layout, nodes: { draft: { x: 5, y: 6 } } });
  session.refreshSources();
  gates[0].resolve();
  assert.equal(await first, result);
  const second = session.checkConnection({ path: 'demo', model: session.modelRef.current });
  session.apply({ model: model('changed'), layout }, { persist: false });
  gates[1].resolve();
  assert.equal(await second, null);
});

for (const operation of ['preview', 'commit']) {
  test(`delayed ${operation} results are discarded after semantic/source changes`, async (t) => {
    const gate = deferred();
    const { session } = fixture(t, {
      [operation]: async () => { await gate.promise; return { ok: true, token: 'late-token', files: [], generated: [], diagnostics: [] }; },
    });
    await session.runCheck();
    if (operation === 'commit') await session.runPreview();
    const running = operation === 'preview' ? session.runPreview() : session.runCommit();
    await flush();
    assert.equal(session.getSnapshot().busy, true);
    if (operation === 'preview') session.apply({ model: model('changed'), layout }, { persist: false });
    else session.refreshSources();
    gate.resolve();
    assert.equal(await running, null);
    assert.equal(session.getSnapshot().preview, null);
    assert.equal(session.getSnapshot().commit, null);
    assert.equal(session.getSnapshot().checkStale, true);
    assert.equal(session.getSnapshot().busy, false);
  });
}

test('disposal cancels debounce and ignores late metadata/save responses', async (t) => {
  clock(t);
  const resolve = deferred();
  const save = deferred();
  const { session, calls, saved } = fixture(t, {
    resolve: async () => resolve.promise,
    save: async (request) => { calls.save.push(request); return save.promise; },
  });
  const resolving = session.resolveEditor();
  session.apply({ model: model('draft'), layout });
  const saving = session.flushSave();
  await flush();
  const before = session.getSnapshot();
  session.dispose();
  resolve.resolve({ api_version: 2, resolved: { nodes: [{ id: 'late' }] }, issues: [] });
  save.resolve({ saved: true, revisions: { 'efw.json': 'late', 'layout.json': 'late' } });
  await resolving;
  assert.equal(await saving, false);
  await tick(t, 6000);
  assert.equal(calls.save.length, 1);
  assert.equal(saved.length, 0);
  assert.equal(session.getSnapshot().model, before.model);
  assert.equal(session.getSnapshot().editorResolved, null);
  assert.equal(session.getSnapshot().dirty, true);
});

test('path replacement prevents old replies from crossing project lifetimes', async (t) => {
  const gate = deferred();
  const { session, saved } = fixture(t, {
    save: async (request) => { await gate.promise; return { saved: true, operation_id: request.operation_id, revisions: { 'efw.json': 'old-m', 'layout.json': 'old-l' } }; },
  });
  session.apply({ model: model('old-draft'), layout }, { persist: false });
  const saving = session.flushSave();
  await flush();
  assert.equal(session.updateExternal({ path: 'other', model: model('other'), layout, modelRevision: 'other-m', layoutRevision: 'other-l' }), true);
  gate.resolve();
  assert.equal(await saving, false);
  assert.equal(session.getSnapshot().model.name, 'other');
  assert.equal(session.getSnapshot().dirty, false);
  assert.equal(saved.length, 0);
});
