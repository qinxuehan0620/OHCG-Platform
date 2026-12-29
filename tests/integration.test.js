'use strict';

// 一体化平台的端到端回归（Node 18+ 内置 node:test + fetch）：
// 编辑器契约 → 生成引擎 → Python 调优内核 → 调优回写 → 重新生成 → zip / HarmonyOS 产物下载。

const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const PORT = 18000 + Math.floor(Math.random() * 500);
const BASE = `http://127.0.0.1:${PORT}`;
let child;
let tempData;

async function waitForServer() {
  for (let i = 0; i < 80; i += 1) {
    try {
      const response = await fetch(`${BASE}/api/integration/health`);
      if (response.ok) return response.json();
    } catch { /* not ready yet */ }
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error('integrated server did not start in time');
}

async function post(pathname, body) {
  const response = await fetch(BASE + pathname, {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body)
  });
  const payload = await response.json();
  return { status: response.status, payload };
}

async function demoInput() {
  const [spec, dict] = await Promise.all([
    fsp.readFile(path.join(ROOT, 'editor', 'public', 'demo-cardspec.json'), 'utf8').then(JSON.parse),
    fsp.readFile(path.join(ROOT, 'editor', 'public', 'demo-param-dict.json'), 'utf8').then(JSON.parse)
  ]);
  return { projectId: 'integration-test', projectName: '一体化回归工程', spec, dict, cardIndex: 0 };
}

before(async () => {
  tempData = await fsp.mkdtemp(path.join(os.tmpdir(), 'ohcg-integrated-test-'));
  child = spawn(process.execPath, ['server.js'], {
    cwd: ROOT, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, OHCG_PORT: String(PORT), OHCG_HOST: '127.0.0.1', OHCG_DATA_DIR: tempData, PYTHONUTF8: '1' }
  });
  let errors = '';
  child.stderr.on('data', (chunk) => { errors += chunk.toString(); });
  try {
    const health = await waitForServer();
    assert.equal(health.ok, true);
    assert.equal(health.editor.integrationBridge, true);
    assert.equal(health.generator.pipeline, true);
    assert.equal(health.tuning.available, true, 'Python 3.10+ tuning bridge should be available');
    assert.equal(health.harmony.hap, true);
  } catch (error) {
    throw new Error(`${error.message}\n${errors}`);
  }
});

after(async () => {
  if (child && !child.killed) {
    child.kill();
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  if (tempData) await fsp.rm(tempData, { recursive: true, force: true });
});

test('serves the integrated Vue editor and exposes integration assets', async () => {
  const html = await (await fetch(`${BASE}/`)).text();
  assert.match(html, /OHCG 航天卡片编辑器/);
  assert.match(html, /integration\.js/);
  const script = await (await fetch(`${BASE}/integration.js`)).text();
  assert.match(script, /__OHCG_EDITOR__/);
  const health = await (await fetch(`${BASE}/health`)).json();
  assert.equal(health.service, 'ohcg-integrated');
});

test('generate: editor CardSpec/dict go through the generator and produce a valid zip', async () => {
  const input = await demoInput();
  const { status, payload } = await post('/api/integration/generate', input);
  assert.equal(status, 200, JSON.stringify(payload));
  assert.equal(payload.ok, true);
  assert.equal(payload.specVersion, '1.3.0');
  assert.equal(payload.componentCount, 2);
  assert.equal(payload.templateHits, 2);
  assert.equal(payload.templateHitRate, 1);
  assert.equal(payload.degradedCount, 0);
  assert.equal(payload.fileCount, 26);
  assert.match(payload.checksum, /^[0-9a-f]{64}$/);
  const zipResponse = await fetch(BASE + payload.zipUrl);
  assert.equal(zipResponse.status, 200);
  assert.equal(zipResponse.headers.get('content-type'), 'application/zip');
  const zip = Buffer.from(await zipResponse.arrayBuffer());
  assert.equal(zip.subarray(0, 4).toString('hex'), '504b0304');
  assert.ok(zip.length > 5000);
  const generatedDir = path.join(tempData, 'generated', 'integration-test');
  const dirs = await fsp.readdir(generatedDir);
  assert.equal(dirs.length, 1);
  const widget = await fsp.readFile(path.join(generatedDir, dirs[0], 'entry/src/main/ets/widget/TelemetryCard.ets'), 'utf8');
  assert.match(widget, /gaugeDashboard/);
  assert.match(widget, /alarmLamp/);
  assert.match(widget, /等待数据/);
  assert.match(widget, /未启用告警/);
  // 回归：EntryAbility 必须声明桌面启动技能，否则从桌面点击图标只会进入“应用信息”页。
  const moduleConfig = JSON.parse(await fsp.readFile(path.join(generatedDir, dirs[0], 'entry/src/main/module.json5'), 'utf8'));
  const entryAbility = moduleConfig.module.abilities.find((item) => item.name === 'EntryAbility');
  assert.ok(entryAbility.skills && entryAbility.skills.length === 1);
  assert.deepEqual(entryAbility.skills[0].entities, ['entity.system.home']);
  assert.deepEqual(entryAbility.skills[0].actions, ['action.system.home']);
  const manifest = JSON.parse(await fsp.readFile(path.join(generatedDir, dirs[0], 'manifest.json'), 'utf8'));
  assert.equal(manifest.templates.length, 2);
  assert.equal(manifest.files.length, 26);
});

test('十卡工程可生成并仿真第 10 张，生成和仿真均拒绝第 11 张', async () => {
  const input = await demoInput();
  input.projectId = 'ten-card-test';
  input.spec = JSON.parse(await fsp.readFile(path.join(ROOT, 'test-data/OHCG-05-TenCards.json'), 'utf8'));
  input.cardIndex = 9;
  const result = await post('/api/integration/generate', input);
  assert.equal(result.status, 200, JSON.stringify(result.payload));
  assert.equal(result.payload.componentCount, 10);
  const root = path.join(tempData, 'generated', input.projectId);
  const [dir] = await fsp.readdir(root);
  const spec = JSON.parse(await fsp.readFile(path.join(root, dir, 'entry/src/main/resources/rawfile/card-spec.json'), 'utf8'));
  assert.deepEqual(spec.cards.map(c => c.name), input.spec.cards.map(c => c.name));
  const tune = await post('/api/integration/tune', input);
  assert.equal(tune.status, 200, JSON.stringify(tune.payload));
  assert.equal(tune.payload.cardIndex, 9);
  input.spec.cards.push({ name: '超出上限', size: '2x2', components: [] });
  for (const action of ['generate', 'tune']) {
    const invalid = await post('/api/integration/' + action, input);
    assert.equal(invalid.status, 422);
    assert.match(invalid.payload.error.message, /10 张/);
  }
});

test('tune → apply → regenerate: editor spec回写到 v1.4.0 且 A-03 由未通过转通过', async () => {
  const input = await demoInput();
  const config = { fps: 30, duration_seconds: 6, scenario: 'jitter', seed: 20261220 };
  const tune = await post('/api/integration/tune', { ...input, config });
  assert.equal(tune.status, 200, JSON.stringify(tune.payload));
  assert.equal(tune.payload.ok, true);
  assert.equal(tune.payload.baseline.acceptance.passed, false);
  assert.ok(tune.payload.advice.length >= 1);
  const first = tune.payload.advice[0];
  assert.ok(first.id && first.title && Array.isArray(first.patches));
  const ids = tune.payload.advice.map((item) => item.id);
  const applied = await post('/api/integration/apply', { ...input, config, adviceIds: ids });
  assert.equal(applied.status, 200, JSON.stringify(applied.payload));
  const payload = applied.payload;
  assert.equal(payload.ok, true);
  assert.equal(payload.verdict.baseline_passed, false);
  assert.equal(payload.verdict.after_passed, true);
  assert.equal(payload.verdict.improved, true);
  assert.equal(payload.spec.specVersion, '1.4.0');
  assert.equal(payload.versionBefore, '1.3.0');
  assert.equal(payload.versionAfter, '1.4.0');
  assert.ok(payload.delta.length >= 1);
  // 回写保留编辑器原有字段，并把调优属性与刷新率写回
  const c1 = payload.spec.cards[0].components.find((item) => item.id === 'c1');
  assert.equal(c1.type, 'gaugeDashboard');
  assert.equal(c1.binding.refreshLevel, 5);
  assert.equal(c1.props.animated, false);
  assert.equal(c1.props.gradient, false);
  // 重新生成的工程版本/校验值与基线不同
  assert.equal(payload.generated.specVersion, '1.4.0');
  assert.equal(payload.generated.fileCount, 26);
  assert.equal(payload.generated.templateHits, 2);
  assert.match(payload.generated.checksum, /^[0-9a-f]{64}$/);
  const zip = Buffer.from(await (await fetch(BASE + payload.generated.zipUrl)).arrayBuffer());
  assert.equal(zip.subarray(0, 4).toString('hex'), '504b0304');
});

test('all eight editor component types generate without degradation and can be tuned', async () => {
  const types = ['valuePanel', 'gaugeDashboard', 'alarmLamp', 'alarmBar', 'timelineCurve', 'commandButton', 'statusItem', 'textFallback'];
  const params = types.map((_, i) => ({
    paramId: `P-20${String(i).padStart(2, '0')}`, name: `遥测参数${i + 1}`, unit: i % 2 ? '℃' : 'V',
    range: { min: 0, max: 100 }, samplePeriod: 200, dataType: 'number', sourceColumn: `c${i}`
  }));
  const components = types.map((type, i) => {
    const col = i % 4; const row = Math.floor(i / 4);
    const component = {
      id: `c${i}`, type,
      rect: { x: 0.03 + col * 0.24, y: 0.05 + row * 0.45, w: 0.21, h: 0.36 },
      binding: { paramId: `P-20${String(i).padStart(2, '0')}`, decimals: 1, refreshLevel: 5 }
    };
    if ([2, 3, 4].includes(i)) component.alarm = { low: 10, high: 80, level: 2, debounceMs: 600 };
    return component;
  });
  const input = {
    projectId: 'all-types', projectName: '全组件演示工程', cardIndex: 0,
    spec: { specVersion: '1.5.0', sdkVersion: '12', cards: [{ name: '全组件演示', size: '4x4', components }], globalPolicy: { defaultRefresh: 5, fallback: 'text' } },
    dict: { version: '1.0.0', params }
  };
  const generated = await post('/api/integration/generate', input);
  assert.equal(generated.status, 200, JSON.stringify(generated.payload));
  assert.equal(generated.payload.componentCount, 8);
  assert.equal(generated.payload.templateHits, 8);
  assert.equal(generated.payload.degradedCount, 0);
  const tuned = await post('/api/integration/tune', { ...input, config: { scenario: 'jitter', fps: 30, duration_seconds: 6 } });
  assert.equal(tuned.status, 200, JSON.stringify(tuned.payload));
  assert.equal(tuned.payload.baseline.acceptance.passed, false);
  assert.ok(tuned.payload.advice.length >= 1);
  const applied = await post('/api/integration/apply', { ...input, config: { scenario: 'jitter', fps: 30, duration_seconds: 6 }, adviceIds: tuned.payload.advice.map((a) => a.id) });
  assert.equal(applied.status, 200, JSON.stringify(applied.payload));
  assert.equal(applied.payload.verdict.after_passed, true);
  assert.equal(applied.payload.generated.specVersion, '1.6.0');
});

test('rejects invalid requests with structured JSON and serves HarmonyOS artifacts', async () => {
  const bad = await post('/api/integration/generate', { projectId: 'bad', spec: { sdkVersion: '12' }, dict: { params: [] } });
  assert.equal(bad.status, 422);
  assert.equal(bad.payload.ok, false);
  assert.ok(bad.payload.error.code);
  const hap = await fetch(`${BASE}/api/integration/harmony/download/hap`);
  assert.equal(hap.status, 200);
  assert.match(hap.headers.get('content-disposition'), /ohcg-demo-unsigned\.hap/);
  const bytes = Buffer.from(await hap.arrayBuffer());
  assert.equal(bytes.subarray(0, 4).toString('hex'), '504b0304');
  assert.equal(bytes.length, fs.statSync(path.join(ROOT, 'artifacts', 'ohcg-demo-unsigned.hap')).size);
});
