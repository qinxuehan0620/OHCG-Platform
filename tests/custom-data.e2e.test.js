'use strict';

// 用 test-data/custom-e2e-case.json 这份独立测试数据跑通平台主链路：
// 结构校验 → 生成 → 三张卡片逐一仿真/回写 → 重新生成 → zip 下载 → 幂等复跑。

const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fsp = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const CASE_PATH = path.join(ROOT, 'test-data', 'custom-e2e-case.json');
const RESULT_DIR = path.join(ROOT, 'test-data', 'results');
const PORT = 18600 + Math.floor(Math.random() * 500);
const BASE = `http://127.0.0.1:${PORT}`;
let child;
let tempData;
let caseData;
let caseText;

function sha256(data) {
  return crypto.createHash('sha256').update(data).digest('hex');
}

function validateAgainstSchema(schema, value, pointer = '$', errors = []) {
  if (!schema || typeof schema !== 'object' || schema === true) return errors;
  if (schema === false) {
    errors.push(`${pointer}: 不允许出现`);
    return errors;
  }

  if ('const' in schema && value !== schema.const) errors.push(`${pointer}: 必须等于 ${JSON.stringify(schema.const)}`);
  if (Array.isArray(schema.enum) && !schema.enum.includes(value)) {
    errors.push(`${pointer}: 不在允许枚举内`);
  }

  if (schema.type) {
    const typeOk = schema.type === 'object' ? value !== null && typeof value === 'object' && !Array.isArray(value)
      : schema.type === 'array' ? Array.isArray(value)
        : schema.type === 'integer' ? Number.isInteger(value)
          : schema.type === 'number' ? typeof value === 'number' && Number.isFinite(value)
            : schema.type === 'string' ? typeof value === 'string'
              : schema.type === 'boolean' ? typeof value === 'boolean'
                : schema.type === 'null' ? value === null : true;
    if (!typeOk) {
      errors.push(`${pointer}: 类型应为 ${schema.type}`);
      return errors;
    }
  }

  if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
    for (const key of schema.required || []) {
      if (!Object.hasOwn(value, key)) errors.push(`${pointer}: 缺少必填字段 ${key}`);
    }
    for (const [key, item] of Object.entries(value)) {
      const childPointer = `${pointer}.${key}`;
      if (schema.properties && Object.hasOwn(schema.properties, key)) {
        validateAgainstSchema(schema.properties[key], item, childPointer, errors);
      } else if (schema.additionalProperties === false) {
        errors.push(`${pointer}: 不允许额外字段 ${key}`);
      }
    }
  }

  if (Array.isArray(value)) {
    if (Number.isInteger(schema.minItems) && value.length < schema.minItems) errors.push(`${pointer}: 元素数不足 ${schema.minItems}`);
    if (Number.isInteger(schema.maxItems) && value.length > schema.maxItems) errors.push(`${pointer}: 元素数超过 ${schema.maxItems}`);
    if (schema.items) value.forEach((item, index) => validateAgainstSchema(schema.items, item, `${pointer}[${index}]`, errors));
  }

  if (typeof value === 'string') {
    if (Number.isInteger(schema.minLength) && value.length < schema.minLength) errors.push(`${pointer}: 字符串过短`);
    if (Number.isInteger(schema.maxLength) && value.length > schema.maxLength) errors.push(`${pointer}: 字符串过长`);
    if (schema.pattern && !new RegExp(schema.pattern, 'u').test(value)) errors.push(`${pointer}: 不匹配模式 ${schema.pattern}`);
  }

  if (typeof value === 'number') {
    if (typeof schema.minimum === 'number' && value < schema.minimum) errors.push(`${pointer}: 小于最小值 ${schema.minimum}`);
    if (typeof schema.maximum === 'number' && value > schema.maximum) errors.push(`${pointer}: 大于最大值 ${schema.maximum}`);
    if (typeof schema.exclusiveMinimum === 'number' && value <= schema.exclusiveMinimum) errors.push(`${pointer}: 必须大于 ${schema.exclusiveMinimum}`);
    if (typeof schema.exclusiveMaximum === 'number' && value >= schema.exclusiveMaximum) errors.push(`${pointer}: 必须小于 ${schema.exclusiveMaximum}`);
  }
  return errors;
}

function nextMinorVersion(version) {
  const [major, minor] = version.split('.').map(Number);
  return `${major}.${minor + 1}.0`;
}

function metricSummary(result) {
  const metrics = result.metrics;
  return {
    passed: result.acceptance.passed,
    renderFps: metrics.render_fps,
    avgFrameTimeMs: metrics.avg_frame_time_ms,
    p95FrameTimeMs: metrics.p95_frame_time_ms,
    memoryGrowthPct: metrics.memory_growth_pct,
    droppedFrames: metrics.dropped_frames
  };
}

function generationEvidence(payload) {
  return {
    specVersion: payload.specVersion,
    checksum: payload.checksum,
    fileCount: payload.fileCount,
    componentCount: payload.componentCount,
    templateHits: payload.templateHits,
    templateHitRate: payload.templateHitRate,
    degradedCount: payload.degradedCount,
    reused: payload.reused,
    zipUrl: payload.zipUrl
  };
}

async function waitForServer() {
  for (let i = 0; i < 80; i += 1) {
    try {
      const response = await fetch(`${BASE}/api/integration/health`);
      if (response.ok) return response.json();
    } catch { /* 服务尚未就绪 */ }
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error('集成服务未在预期时间内启动');
}

async function post(pathname, body) {
  const response = await fetch(BASE + pathname, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body)
  });
  let payload;
  try { payload = await response.json(); }
  catch { payload = { ok: false, error: { code: 'NON_JSON_RESPONSE', message: '响应不是 JSON' } }; }
  return { status: response.status, payload };
}

async function downloadZip(url) {
  const response = await fetch(BASE + url);
  assert.equal(response.status, 200, `zip 下载失败：${url}`);
  assert.equal(response.headers.get('content-type'), 'application/zip');
  const bytes = Buffer.from(await response.arrayBuffer());
  assert.equal(bytes.subarray(0, 4).toString('hex'), '504b0304', 'zip 文件头应为 PK');
  assert.ok(bytes.length > 5000, 'zip 文件不应为空壳');
  return bytes;
}

before(async () => {
  caseText = await fsp.readFile(CASE_PATH, 'utf8');
  caseData = JSON.parse(caseText);
  tempData = await fsp.mkdtemp(path.join(os.tmpdir(), 'ohcg-custom-e2e-'));
  await fsp.mkdir(RESULT_DIR, { recursive: true });
  child = spawn(process.execPath, ['server.js'], {
    cwd: ROOT,
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
    env: {
      ...process.env,
      OHCG_PORT: String(PORT),
      OHCG_HOST: '127.0.0.1',
      OHCG_DATA_DIR: tempData,
      PYTHONUTF8: '1'
    }
  });
  let errors = '';
  child.stderr.on('data', (chunk) => { errors += chunk.toString(); });
  try {
    const health = await waitForServer();
    assert.equal(health.ok, true);
    assert.equal(health.editor.dist, true);
    assert.equal(health.editor.integrationBridge, true);
    assert.equal(health.generator.pipeline, true);
    assert.equal(health.tuning.available, true, '调优 Python 内核应可用');
    assert.equal(health.tuning.bridge, true);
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

test('自定义测试数据：3 张卡片、12 个组件、8 类组件可生成、调优并回写', async (t) => {
  const specSchema = JSON.parse(await fsp.readFile(path.join(ROOT, 'editor', 'common-contract', 'cardspec.schema.json'), 'utf8'));
  const dictSchema = JSON.parse(await fsp.readFile(path.join(ROOT, 'editor', 'common-contract', 'param-dict.schema.json'), 'utf8'));
  const initialSchemaErrors = [
    ...validateAgainstSchema(specSchema, caseData.spec),
    ...validateAgainstSchema(dictSchema, caseData.dict)
  ];
  assert.deepEqual(initialSchemaErrors, [], '初始测试数据必须严格满足公共 JSON Schema');

  const domain = await import(require('node:url').pathToFileURL(path.join(ROOT, 'editor', 'src', 'domain.js')));
  assert.deepEqual(domain.validate(caseData.spec, caseData.dict), [], '初始测试数据必须通过编辑器规则校验');

  const allTypes = ['valuePanel', 'gaugeDashboard', 'alarmLamp', 'alarmBar', 'timelineCurve', 'commandButton', 'statusItem', 'textFallback'];
  const fixtureTypes = caseData.spec.cards.flatMap((card) => card.components.map((component) => component.type));
  assert.deepEqual([...new Set(fixtureTypes)].sort(), [...allTypes].sort());
  assert.equal(fixtureTypes.length, 12);
  assert.equal(caseData.dict.params.length, 12);
  assert.deepEqual(caseData.spec.cards.map((card) => card.components.length), [4, 4, 4]);
  assert.deepEqual(caseData.spec.cards.map((card) => card.size), ['4x4', '4x4', '2x2']);
  assert.deepEqual([...new Set(caseData.dict.params.map((param) => param.dataType))].sort(), ['boolean', 'enum', 'number']);

  const report = {
    name: 'OHCG 一体化平台自定义测试数据端到端结果',
    generatedAt: new Date().toISOString(),
    fixture: path.relative(ROOT, CASE_PATH).split(path.sep).join('/'),
    fixtureSha256: sha256(caseText),
    runtime: { node: process.version, platform: process.platform },
    fixtureCheck: {
      componentCount: fixtureTypes.length,
      cardCount: caseData.spec.cards.length,
      parameterCount: caseData.dict.params.length,
      componentTypes: [...new Set(fixtureTypes)].sort(),
      paramDataTypes: [...new Set(caseData.dict.params.map((param) => param.dataType))].sort(),
      jsonSchemaErrors: initialSchemaErrors.length,
      editorDomainIssues: 0
    },
    tuningRounds: [],
    warnings: [],
    result: 'failed'
  };

  try {
    const health = await (await fetch(`${BASE}/api/integration/health`)).json();
    report.runtime.python = health.tuning.python;
    const home = await fetch(`${BASE}/`);
    assert.equal(home.status, 200);
    const html = await home.text();
    assert.match(html, /OHCG 航天卡片编辑器/);
    assert.match(html, /integration\.js/);
    const healthClassic = await (await fetch(`${BASE}/health`)).json();
    assert.equal(healthClassic.service, 'ohcg-integrated');

    const baseline = await post('/api/integration/generate', caseData);
    assert.equal(baseline.status, 200, JSON.stringify(baseline.payload));
    assert.equal(baseline.payload.ok, true);
    assert.equal(baseline.payload.specVersion, '1.3.0');
    assert.equal(baseline.payload.componentCount, 12);
    assert.equal(baseline.payload.templateHits, 12);
    assert.equal(baseline.payload.templateHitRate, 1);
    assert.equal(baseline.payload.degradedCount, 0);
    assert.equal(baseline.payload.fileCount, 26);
    assert.match(baseline.payload.checksum, /^[0-9a-f]{64}$/);
    const baselineZip = await downloadZip(baseline.payload.zipUrl);
    const baselineZipPath = path.join(RESULT_DIR, 'custom-e2e-baseline-v1.3.0.zip');
    await fsp.writeFile(baselineZipPath, baselineZip);
    report.baselineGeneration = {
      ...generationEvidence(baseline.payload),
      zipBytes: baselineZip.length,
      zipSha256: sha256(baselineZip)
    };

    const manifestResponse = await fetch(BASE + baseline.payload.manifestUrl);
    assert.equal(manifestResponse.status, 200);
    const exported = await manifestResponse.json();
    assert.equal(exported.manifest.templates.length, 12);
    assert.equal(exported.manifest.files.length, 26);
    assert.equal(exported.manifest.templates.filter((item) => item.degraded).length, 0);

    let currentSpec = structuredClone(caseData.spec);
    for (let cardIndex = 0; cardIndex < caseData.spec.cards.length; cardIndex += 1) {
      const card = currentSpec.cards[cardIndex];
      const requestBody = { ...caseData, spec: currentSpec, cardIndex };
      const tuned = await post('/api/integration/tune', requestBody);
      assert.equal(tuned.status, 200, JSON.stringify(tuned.payload));
      assert.equal(tuned.payload.ok, true);
      assert.equal(tuned.payload.cardIndex, cardIndex);
      assert.equal(tuned.payload.baseline.acceptance.passed, false, `第 ${cardIndex + 1} 张卡片应存在可调优项`);
      assert.ok(tuned.payload.advice.length >= 1, `第 ${cardIndex + 1} 张卡片应生成调优建议`);
      for (const advice of tuned.payload.advice) assert.ok(advice.id && advice.title && Array.isArray(advice.patches));

      const beforeCard = structuredClone(card);
      const untouchedBefore = currentSpec.cards.filter((_, index) => index !== cardIndex);
      const applied = await post('/api/integration/apply', {
        ...requestBody,
        adviceIds: tuned.payload.advice.map((advice) => advice.id)
      });
      assert.equal(applied.status, 200, JSON.stringify(applied.payload));
      assert.equal(applied.payload.ok, true);
      assert.equal(applied.payload.verdict.baseline_passed, false);
      assert.equal(applied.payload.verdict.after_passed, true);
      assert.equal(applied.payload.verdict.improved, true);
      assert.equal(applied.payload.versionBefore, currentSpec.specVersion);
      assert.equal(applied.payload.versionAfter, nextMinorVersion(currentSpec.specVersion));
      assert.ok(applied.payload.delta.length >= 1);
      const afterSpec = applied.payload.spec;
      assert.equal(afterSpec.specVersion, applied.payload.versionAfter);
      assert.equal(afterSpec.cards.length, 3);
      assert.equal(afterSpec.cards.reduce((sum, item) => sum + item.components.length, 0), 12);
      assert.deepEqual(
        afterSpec.cards[cardIndex].components.map((component) => component.type),
        beforeCard.components.map((component) => component.type)
      );
      assert.deepEqual(
        afterSpec.cards[cardIndex].components.map((component) => component.id),
        beforeCard.components.map((component) => component.id)
      );
      assert.deepEqual(
        afterSpec.cards.filter((_, index) => index !== cardIndex),
        untouchedBefore,
        `调优第 ${cardIndex + 1} 张卡片时不应改动其它卡片`
      );
      assert.deepEqual(
        applied.payload.spec.cards[cardIndex].components.map((component) => component.binding.paramId),
        beforeCard.components.map((component) => component.binding.paramId)
      );
      assert.equal(applied.payload.generated.specVersion, applied.payload.versionAfter);
      assert.equal(applied.payload.generated.componentCount, 12);
      assert.equal(applied.payload.generated.templateHits, 12);
      assert.equal(applied.payload.generated.degradedCount, 0);
      assert.equal(applied.payload.generated.fileCount, 26);
      assert.match(applied.payload.generated.checksum, /^[0-9a-f]{64}$/);

      report.tuningRounds.push({
        cardIndex,
        cardName: beforeCard.name,
        config: tuned.payload.simulation,
        adviceIds: tuned.payload.advice.map((advice) => advice.id),
        adviceTitles: tuned.payload.advice.map((advice) => advice.title),
        baseline: metricSummary(tuned.payload.baseline),
        versionBefore: applied.payload.versionBefore,
        versionAfter: applied.payload.versionAfter,
        after: metricSummary(applied.payload.after),
        verdict: applied.payload.verdict,
        delta: applied.payload.delta,
        generated: generationEvidence(applied.payload.generated)
      });
      currentSpec = afterSpec;
    }

    assert.equal(currentSpec.specVersion, '1.6.0');
    const final = await post('/api/integration/generate', { ...caseData, spec: currentSpec });
    assert.equal(final.status, 200, JSON.stringify(final.payload));
    assert.equal(final.payload.ok, true);
    assert.equal(final.payload.specVersion, '1.6.0');
    assert.equal(final.payload.componentCount, 12);
    assert.equal(final.payload.templateHits, 12);
    assert.equal(final.payload.degradedCount, 0);
    assert.equal(final.payload.fileCount, 26);
    assert.match(final.payload.checksum, /^[0-9a-f]{64}$/);
    assert.notEqual(final.payload.checksum, baseline.payload.checksum);
    const finalZip = await downloadZip(final.payload.zipUrl);
    const finalZipPath = path.join(RESULT_DIR, 'custom-e2e-final-v1.6.0.zip');
    await fsp.writeFile(finalZipPath, finalZip);
    report.finalGeneration = {
      ...generationEvidence(final.payload),
      zipBytes: finalZip.length,
      zipSha256: sha256(finalZip)
    };

    const repeated = await post('/api/integration/generate', { ...caseData, spec: currentSpec });
    assert.equal(repeated.status, 200);
    assert.equal(repeated.payload.ok, true);
    assert.equal(repeated.payload.reused, true);
    assert.equal(repeated.payload.checksum, final.payload.checksum);
    report.idempotentRepeat = { reused: repeated.payload.reused, sameChecksum: true };

    const tunedSchemaErrors = validateAgainstSchema(specSchema, currentSpec);
    const tunedComponentsWithProps = currentSpec.cards
      .flatMap((card) => card.components)
      .filter((component) => component.props !== undefined).length;
    assert.deepEqual(tunedSchemaErrors, [], '调优回写后的 CardSpec 必须严格满足公共 JSON Schema');
    assert.equal(tunedComponentsWithProps, 12);
    const tunedSpecPath = path.join(RESULT_DIR, 'custom-e2e-tuned-cardspec.json');
    await fsp.writeFile(tunedSpecPath, JSON.stringify(currentSpec, null, 2) + '\n', 'utf8');
    report.tunedSpecFile = path.relative(ROOT, tunedSpecPath).split(path.sep).join('/');
    report.contractCheck = {
      initialSpecSchemaErrors: 0,
      tunedSpecSchemaErrors: tunedSchemaErrors.length,
      tunedComponentsWithProps,
      sample: tunedSchemaErrors.slice(0, 3)
    };

    report.result = 'passed';
    await fsp.writeFile(path.join(RESULT_DIR, 'custom-e2e-report.json'), JSON.stringify(report, null, 2) + '\n', 'utf8');
    t.diagnostic(`baseline=${report.baselineGeneration.checksum.slice(0, 12)} final=${report.finalGeneration.checksum.slice(0, 12)} rounds=${report.tuningRounds.length} warnings=${report.warnings.length}`);
  } catch (error) {
    report.error = { name: error.name, message: error.message };
    await fsp.writeFile(path.join(RESULT_DIR, 'custom-e2e-report.json'), JSON.stringify(report, null, 2) + '\n', 'utf8');
    throw error;
  }
});
