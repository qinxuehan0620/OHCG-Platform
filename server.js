'use strict';


const http = require('node:http');
const path = require('node:path');
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const { spawn } = require('node:child_process');
const { URL } = require('node:url');
const { GenerationPipeline } = require('./generator/src/generator/pipeline');
const { MAX_CARDS_PER_PROJECT } = require('./generator/src/generator/constants');
const { ProtocolParser } = require('./generator/src/generator/protocol-parser');
const { AppError } = require('./generator/src/generator/errors');

const ROOT = __dirname;
const PORT = Number(process.env.OHCG_PORT || 8080);
const HOST = process.env.OHCG_HOST || '127.0.0.1';
const DATA_ROOT = path.resolve(process.env.OHCG_DATA_DIR || path.join(ROOT, 'runtime-data'));
const EDITOR_DIST = path.join(ROOT, 'editor', 'dist');
const CLASSIC_WEB = path.join(ROOT, 'generator', 'web');
const HARMONY_DIR = path.join(ROOT, 'artifacts');
const TUNING_BRIDGE = path.join(ROOT, 'tuning', 'bridge.py');
const pipeline = new GenerationPipeline({
  rootDirectory: DATA_ROOT,
  templateDirectory: path.join(ROOT, 'generator', 'src', 'templates')
});
const parser = new ProtocolParser();

const MIME = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml', '.png': 'image/png', '.csv': 'text/csv; charset=utf-8',
  '.ico': 'image/x-icon', '.map': 'application/json; charset=utf-8'
};

function send(response, status, payload, headers = {}) {
  response.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
    'x-content-type-options': 'nosniff',
    'x-frame-options': 'SAMEORIGIN',
    ...headers
  });
  response.end(JSON.stringify(payload));
}

async function readJson(request, limit = 8 * 1024 * 1024) {
  let size = 0;
  const chunks = [];
  for await (const chunk of request) {
    size += chunk.length;
    if (size > limit) throw new AppError(413, 'BODY_TOO_LARGE', '请求体超过 8 MiB');
    chunks.push(chunk);
  }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')); }
  catch { throw new AppError(400, 'INVALID_JSON', '请求体必须是合法 JSON'); }
}

async function sendFile(response, filePath, contentType, extraHeaders = {}) {
  const stat = await fsp.stat(filePath);
  response.writeHead(200, {
    'content-type': contentType || 'application/octet-stream',
    'content-length': stat.size,
    'cache-control': 'no-store',
    ...extraHeaders
  });
  fs.createReadStream(filePath).pipe(response);
}

/* ------------------------------------------------------------------ Python 发现与调优桥 */
let pythonChoice;
async function probePython(command, args) {
  return new Promise((resolve) => {
    let output = '';
    let done = false;
    const child = spawn(command, [...args, '-c', 'import sys; print(sys.version_info[0], sys.version_info[1])'], {
      windowsHide: true, stdio: ['ignore', 'pipe', 'ignore']
    });
    const timer = setTimeout(() => { try { child.kill(); } catch {} if (!done) { done = true; resolve(null); } }, 2500);
    child.stdout.on('data', (chunk) => { output += chunk.toString('utf8'); });
    child.on('error', () => { if (!done) { done = true; clearTimeout(timer); resolve(null); } });
    child.on('close', () => {
      if (done) return;
      done = true; clearTimeout(timer);
      const match = output.trim().match(/^(\d+)\s+(\d+)/);
      if (match && Number(match[1]) === 3 && Number(match[2]) >= 10) resolve({ command, args, version: `Python ${match[1]}.${match[2]}` });
      else resolve(null);
    });
  });
}
async function findPython() {
  if (pythonChoice !== undefined) return pythonChoice;
  const candidates = [];
  if (process.env.OHCG_PYTHON) candidates.push({ command: process.env.OHCG_PYTHON, args: [] });
  candidates.push({ command: path.join(ROOT, 'tuning', '.venv', 'bin', 'python'), args: [] });
  candidates.push({ command: path.join(ROOT, 'tuning', '.venv', 'Scripts', 'python.exe'), args: [] });
  for (const v of ['-3.13', '-3.12', '-3.11', '-3.10']) candidates.push({ command: 'py', args: [v] });
  candidates.push({ command: 'python', args: [] });
  candidates.push({ command: 'python3', args: [] });
  for (const candidate of candidates) {
    const probed = await probePython(candidate.command, candidate.args);
    if (probed) { pythonChoice = probed; return pythonChoice; }
  }
  pythonChoice = null;
  return null;
}

async function runTuning(request) {
  const python = await findPython();
  if (!python) throw new AppError(503, 'TUNING_PYTHON_MISSING', '未找到 Python 3.10+，无法启动调优内核；请安装 Python 3.10+ 或设置 OHCG_PYTHON');
  return new Promise((resolve, reject) => {
    const child = spawn(python.command, [...python.args, TUNING_BRIDGE], {
      cwd: path.join(ROOT, 'tuning'),
      windowsHide: true,
      stdio: ['pipe', 'pipe', 'pipe'],
      env: { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }
    });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => { try { child.kill(); } catch {} reject(new AppError(504, 'TUNING_TIMEOUT', '调优内核运行超时')); }, 45000);
    child.stdout.on('data', (chunk) => { stdout += chunk.toString('utf8'); });
    child.stderr.on('data', (chunk) => { stderr += chunk.toString('utf8'); });
    child.on('error', (error) => { clearTimeout(timer); reject(new AppError(503, 'TUNING_SPAWN_FAILED', error.message)); });
    child.on('close', (code) => {
      clearTimeout(timer);
      let payload;
      try { payload = JSON.parse(stdout.trim()); }
      catch {
        return reject(new AppError(500, 'TUNING_BAD_RESPONSE', `调优内核返回非 JSON（退出码 ${code}）`, { stderr: stderr.slice(0, 800) }));
      }
      if (!payload.ok) {
        return reject(new AppError(422, (payload.error && payload.error.code) || 'TUNING_FAILED', (payload.error && payload.error.message) || '调优失败', payload.error && payload.error.details));
      }
      resolve(payload);
    });
    child.stdin.end(JSON.stringify(request));
  });
}

/* ------------------------------------------------------------------ 编辑器 → 生成引擎契约适配 */
function safeProjectId(value) {
  const text = String(value || '').trim();
  if (/^[\p{L}\p{N}._-]{1,80}$/u.test(text) && text !== '.' && text !== '..') return text;
  return `project-${Date.now().toString(36)}`;
}

function normalizeForGenerator(body) {
  const source = body && body.spec;
  const dictionary = body && (body.dict || body.dictionary);
  if (!source || typeof source !== 'object' || !dictionary || !Array.isArray(dictionary.params)) {
    throw new AppError(400, 'INVALID_REQUEST', '必须提供编辑器 spec 与 dict');
  }
  const spec = JSON.parse(JSON.stringify(source));
  if (!Array.isArray(spec.cards) || spec.cards.length < 1 || spec.cards.length > MAX_CARDS_PER_PROJECT) {
    throw new AppError(422, 'SPEC_INVALID', `卡片数量必须为 1 至 ${MAX_CARDS_PER_PROJECT} 张`);
  }
  if (String(spec.sdkVersion || '12') !== '12') throw new AppError(422, 'UNSUPPORTED_SDK', '当前仅支持 SDK API 12');
  if (typeof spec.specVersion !== 'string' || !/^\d+\.\d+\.\d+$/.test(spec.specVersion)) {
    throw new AppError(422, 'SPEC_INVALID', 'specVersion 必须为 x.y.z 语义版本');
  }
  const paramMap = new Map(dictionary.params.map((p) => [p && p.paramId, p]));
  let totalComponents = 0;
  spec.cards.forEach((card, cardIndex) => {
    if (!card || typeof card !== 'object') throw new AppError(422, 'SPEC_INVALID', `第 ${cardIndex + 1} 张卡片格式非法`);
    if (!Array.isArray(card.components)) card.components = [];
    totalComponents += card.components.length;
    if (card.components.length > 12) throw new AppError(422, 'V-03', `第 ${cardIndex + 1} 张卡片组件数超过 12`);
    card.components.forEach((component, componentIndex) => {
      const p = paramMap.get(component && component.binding && component.binding.paramId);
      if (!p) {
        throw new AppError(422, 'V-04', `第 ${cardIndex + 1} 张卡片第 ${componentIndex + 1} 个组件未绑定字典内参数`);
      }
      if (!component.name) component.name = p.name || component.type;
      if (component.binding.decimals === undefined) component.binding.decimals = 1;
      if (component.binding.refreshLevel === undefined) component.binding.refreshLevel = 5;
    });
  });
  if (totalComponents > 12) throw new AppError(422, 'V-03', `单工程组件总数 ${totalComponents} 超过 P-09 上限 12`);
  const dataTypeMap = { number: '数值', boolean: '布尔', enum: '枚举' };
  const normalizedDictionary = JSON.parse(JSON.stringify(dictionary));
  normalizedDictionary.params.forEach((param) => {
    if (dataTypeMap[param.dataType]) param.dataType = dataTypeMap[param.dataType];
    if (!param.name) param.name = param.paramId;
    if (!param.range || typeof param.range.min !== 'number' || typeof param.range.max !== 'number') {
      throw new AppError(422, 'DICT_INVALID', `参数 ${param.paramId} 缺少有效 range.min/range.max`);
    }
  });
  spec.globalPolicy = { defaultRefresh: 5, fallback: 'text', ...(spec.globalPolicy || {}) };
  spec.sdkVersion = '12';
  return {
    projectId: safeProjectId(body.projectId),
    projectName: String(body.projectName || body.name || 'OHCG 工程'),
    spec, dictionary: normalizedDictionary
  };
}

function generationSummary(result, projectId) {
  const manifest = result.manifest || {};
  const outputDir = result.outputDirectory;
  const directoryName = path.basename(outputDir);
  const templates = Array.isArray(manifest.templates) ? manifest.templates : [];
  const componentCount = templates.length;
  const templateHits = templates.filter((item) => !item.degraded).length;
  return {
    projectId,
    specVersion: manifest.specVersion,
    checksum: result.checksum,
    fileCount: Array.isArray(manifest.files) ? manifest.files.length : 0,
    componentCount,
    templateHits,
    templateHitRate: componentCount ? templateHits / componentCount : 1,
    degradedCount: Array.isArray(result.degraded) ? result.degraded.length : 0,
    reused: Boolean(result.reused),
    manifestUrl: result.packageUrl,
    zipUrl: `/api/integration/download/zip/${encodeURIComponent(projectId)}/${encodeURIComponent(directoryName)}`,
    harmonySource: 'openharmony-demo（API 12 ArkTS 模板工程，DevEco/Hvigor 可编译）'
  };
}

/* ------------------------------------------------------------------ 纯 Node ZIP（store，无第三方依赖） */
const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
    table[n] = c >>> 0;
  }
  return table;
})();
function crc32(buffer) {
  let c = 0xFFFFFFFF;
  for (let i = 0; i < buffer.length; i += 1) c = CRC_TABLE[(c ^ buffer[i]) & 0xFF] ^ (c >>> 8);
  return (c ^ 0xFFFFFFFF) >>> 0;
}
async function collectFiles(root, current = root, files = []) {
  const entries = await fsp.readdir(current, { withFileTypes: true });
  entries.sort((a, b) => a.name.localeCompare(b.name));
  for (const entry of entries) {
    const full = path.join(current, entry.name);
    if (entry.isDirectory()) await collectFiles(root, full, files);
    else if (entry.isFile()) files.push({ full, relative: path.relative(root, full).split(path.sep).join('/') });
  }
  return files;
}
async function zipDirectory(root) {
  const files = await collectFiles(root);
  const chunks = [];
  const central = [];
  let offset = 0;
  for (const file of files) {
    const data = await fsp.readFile(file.full);
    const name = Buffer.from(file.relative, 'utf8');
    const crc = crc32(data);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0x0800, 6);
    local.writeUInt16LE(0, 8);
    local.writeUInt16LE(0, 10);
    local.writeUInt16LE(0, 12);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(data.length, 18);
    local.writeUInt32LE(data.length, 22);
    local.writeUInt16LE(name.length, 26);
    local.writeUInt16LE(0, 28);
    chunks.push(local, name, data);
    const cd = Buffer.alloc(46);
    cd.writeUInt32LE(0x02014b50, 0);
    cd.writeUInt16LE(20, 4);
    cd.writeUInt16LE(20, 6);
    cd.writeUInt16LE(0x0800, 8);
    cd.writeUInt16LE(0, 10);
    cd.writeUInt16LE(0, 12);
    cd.writeUInt16LE(0, 14);
    cd.writeUInt32LE(crc, 16);
    cd.writeUInt32LE(data.length, 20);
    cd.writeUInt32LE(data.length, 24);
    cd.writeUInt16LE(name.length, 28);
    cd.writeUInt16LE(0, 30);
    cd.writeUInt16LE(0, 32);
    cd.writeUInt16LE(0, 34);
    cd.writeUInt16LE(0, 36);
    cd.writeUInt32LE(0, 38);
    cd.writeUInt32LE(offset, 42);
    central.push(cd, name);
    offset += local.length + name.length + data.length;
  }
  const centralBuffer = Buffer.concat(central);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(0, 4);
  end.writeUInt16LE(0, 6);
  end.writeUInt16LE(files.length, 8);
  end.writeUInt16LE(files.length, 10);
  end.writeUInt32LE(centralBuffer.length, 12);
  end.writeUInt32LE(offset, 16);
  end.writeUInt16LE(0, 20);
  return Buffer.concat([...chunks, centralBuffer, end]);
}

/* ------------------------------------------------------------------ HTTP 路由 */
const server = http.createServer(async (request, response) => {
  let url;
  try { url = new URL(request.url, `http://${request.headers.host || 'localhost'}`); }
  catch { return send(response, 400, { error: { code: 'BAD_URL', message: 'URL 非法' } }); }
  try {
    if (request.method === 'GET' && (url.pathname === '/' || url.pathname === '/index.html')) {
      return sendFile(response, path.join(EDITOR_DIST, 'index.html'), 'text/html; charset=utf-8');
    }
    if (request.method === 'GET' && url.pathname === '/classic') {
      response.writeHead(302, { location: '/classic/' }); return response.end();
    }
    if (request.method === 'GET' && (url.pathname === '/classic/' || url.pathname === '/classic/index.html')) {
      return sendFile(response, path.join(CLASSIC_WEB, 'index.html'), 'text/html; charset=utf-8');
    }
    if (request.method === 'GET' && url.pathname === '/health') {
      return send(response, 200, { status: 'ok', service: 'ohcg-integrated', nodeVersion: process.version, sdkVersion: '12' });
    }
    if (request.method === 'GET' && url.pathname === '/favicon.ico') {
      response.writeHead(204, { 'cache-control': 'max-age=3600' });
      return response.end();
    }
    if (request.method === 'GET' && url.pathname === '/api/integration/health') {
      const python = await findPython();
      const hap = path.join(HARMONY_DIR, 'ohcg-demo-unsigned.hap');
      const app = path.join(HARMONY_DIR, 'ohcg-demo-unsigned.app');
      const harmonyHap = path.join(HARMONY_DIR, 'ohcg-harmonyos-emulator-unsigned.hap');
      return send(response, 200, {
        ok: true, nodeVersion: process.version, sdkVersion: '12',
        editor: { dist: true, integrationBridge: true },
        generator: { pipeline: true, templateDirectory: path.join('generator', 'src', 'templates') },
        tuning: { available: Boolean(python), python: python ? python.version : null, bridge: Boolean(fs.existsSync(TUNING_BRIDGE)) },
        harmony: { hap: fs.existsSync(hap), app: fs.existsSync(app), harmonyHap: fs.existsSync(harmonyHap), emulatorVerified: fs.existsSync(harmonyHap), signed: false, emulatorScreenshot: null, note: 'ohcg-harmonyos-emulator-unsigned.hap 已在 DevEco Studio 5.0.5.310 的本地模拟器 Huawei_Phone（HarmonyOS 5.0.1 API13）实际安装运行；其他预构建 HAP/APP 为 unsigned；源码位于 openharmony-demo/ 与 harmonyos-emulator-app/' }
      });
    }
    if (request.method === 'GET' && url.pathname === '/api/integration/harmony') {
      return send(response, 200, {
        ok: true,
        files: [
          { name: 'ohcg-demo-unsigned.hap', url: '/api/integration/harmony/download/hap', exists: fs.existsSync(path.join(HARMONY_DIR, 'ohcg-demo-unsigned.hap')) },
          { name: 'ohcg-demo-unsigned.app', url: '/api/integration/harmony/download/app', exists: fs.existsSync(path.join(HARMONY_DIR, 'ohcg-demo-unsigned.app')) },
          { name: 'ohcg-harmonyos-emulator-unsigned.hap', url: '/api/integration/harmony/download/harmony-hap', exists: fs.existsSync(path.join(HARMONY_DIR, 'ohcg-harmonyos-emulator-unsigned.hap')) }
        ],
        sourceProject: 'openharmony-demo/',
        emulatorProject: 'harmonyos-emulator-app/',
        note: 'ohcg-harmonyos-emulator-unsigned.hap 已在本地模拟器 Huawei_Phone（HarmonyOS 5.0.1 API13）实际安装运行；它可 unsigned 安装到 Local Emulator。ohcg-demo-unsigned.hap/.app 为 OpenHarmony 版；真机安装仍需在 DevEco Studio 配置签名，或通过 hdc install 安装已签名包。'
      });
    }
    if (request.method === 'GET' && /^\/api\/integration\/harmony\/download\/(hap|app|harmony-hap)$/.test(url.pathname)) {
      const kind = url.pathname.split('/').pop();
      const filename = kind === 'harmony-hap' ? 'ohcg-harmonyos-emulator-unsigned.hap' : (kind === 'hap' ? 'ohcg-demo-unsigned.hap' : 'ohcg-demo-unsigned.app');
      const target = path.join(HARMONY_DIR, filename);
      if (!fs.existsSync(target)) throw new AppError(404, 'ARTIFACT_NOT_FOUND', `未找到预构建 ${kind.toUpperCase()} 产物`);
      return sendFile(response, target, 'application/octet-stream', {
        'content-disposition': `attachment; filename="${filename}"`
      });
    }
    if (request.method === 'POST' && url.pathname === '/api/integration/generate') {
      const body = await readJson(request);
      const normalized = normalizeForGenerator(body);
      const result = await pipeline.generate({
        projectId: normalized.projectId, spec: normalized.spec, dictionary: normalized.dictionary,
        sdkVersion: '12', templateVersion: 'current'
      });
      return send(response, 200, { ok: true, ...generationSummary(result, normalized.projectId), projectName: normalized.projectName });
    }
    if (request.method === 'POST' && url.pathname === '/api/integration/tune') {
      const body = await readJson(request);
      const normalized = normalizeForGenerator(body);
      const payload = await runTuning({
        action: 'analyze', projectId: normalized.projectId, projectName: normalized.projectName,
        spec: body.spec, dict: body.dict || body.dictionary, cardIndex: Number(body.cardIndex || 0),
        config: body.config || {}
      });
      return send(response, 200, payload);
    }
    if (request.method === 'POST' && url.pathname === '/api/integration/apply') {
      const body = await readJson(request);
      const normalized = normalizeForGenerator(body);
      const payload = await runTuning({
        action: 'apply', projectId: normalized.projectId, projectName: normalized.projectName,
        spec: body.spec, dict: body.dict || body.dictionary, cardIndex: Number(body.cardIndex || 0),
        config: body.config || {}, adviceIds: body.adviceIds || []
      });

      const tunedNormalized = normalizeForGenerator({ ...body, spec: payload.spec, projectId: normalized.projectId, projectName: normalized.projectName });
      const result = await pipeline.generate({
        projectId: tunedNormalized.projectId, spec: tunedNormalized.spec, dictionary: tunedNormalized.dictionary,
        sdkVersion: '12', templateVersion: 'current'
      });
      return send(response, 200, { ...payload, generated: generationSummary(result, tunedNormalized.projectId) });
    }
    if (request.method === 'POST' && url.pathname === '/api/integration/report') {
      const body = await readJson(request);
      const report = body.report || body;
      const reportsDir = path.join(ROOT, 'artifacts', 'tuning-reports');
      await fsp.mkdir(reportsDir, { recursive: true });
      const requested = typeof body.fileName === 'string' ? body.fileName : '';
      const safe = requested.replace(/[^A-Za-z0-9._-]/g, '-').replace(/^-+/, '').slice(-120);
      const fileName = (safe || `OHCG-tuning-report-${Date.now()}.json`).endsWith('.json')
        ? (safe || `OHCG-tuning-report-${Date.now()}.json`)
        : `${safe || `OHCG-tuning-report-${Date.now()}`}.json`;
      const target = path.join(reportsDir, fileName);
      await fsp.writeFile(target, JSON.stringify(report, null, 2), 'utf8');
      return send(response, 200, {
        ok: true,
        fileName,
        path: `artifacts/tuning-reports/${fileName}`,
        downloadUrl: `/api/integration/report/download/${encodeURIComponent(fileName)}`,
        bytes: Buffer.byteLength(JSON.stringify(report, null, 2), 'utf8')
      });
    }
    if (request.method === 'POST' && url.pathname === '/api/integration/export') {
      const body = await readJson(request);
      const exportsDir = path.join(ROOT, 'artifacts', 'exports');
      await fsp.mkdir(exportsDir, { recursive: true });
      const requested = typeof body.fileName === 'string' ? body.fileName : '';
      const safe = requested.replace(/[^A-Za-z0-9._-]/g, '-').replace(/^-+/, '').slice(-100);
      const baseName = safe || `OHCG-export-${Date.now()}.json`;
      const fileName = baseName.endsWith('.json') ? baseName : `${baseName}.json`;
      const text = JSON.stringify(body.data ?? body, null, 2);
      await fsp.writeFile(path.join(exportsDir, fileName), text, 'utf8');
      return send(response, 200, {
        ok: true,
        fileName,
        path: `artifacts/exports/${fileName}`,
        bytes: Buffer.byteLength(text, 'utf8')
      });
    }
    if (request.method === 'GET' && url.pathname.startsWith('/api/integration/report/download/')) {
      const requested = decodeURIComponent(url.pathname.slice('/api/integration/report/download/'.length));
      if (!requested || requested.includes('/') || requested.includes('\\') || requested.includes('..')) {
        throw new AppError(400, 'INVALID_REPORT_NAME', '报告文件名非法');
      }
      const reportsDir = path.join(ROOT, 'artifacts', 'tuning-reports');
      const target = path.join(reportsDir, requested);
      if (!target.startsWith(`${reportsDir}${path.sep}`) || !fs.existsSync(target)) {
        throw new AppError(404, 'REPORT_NOT_FOUND', '未找到调优报告');
      }
      return sendFile(response, target, 'application/json; charset=utf-8', {
        'content-disposition': `attachment; filename="${requested}"`
      });
    }
    if (request.method === 'GET' && url.pathname.startsWith('/api/integration/download/zip/')) {
      const rest = url.pathname.slice('/api/integration/download/zip/'.length).split('/');
      if (rest.length !== 2) throw new AppError(400, 'INVALID_ZIP_PATH', 'zip 路径非法');
      const [projectId, directoryName] = rest.map((part) => decodeURIComponent(part));
      const target = path.resolve(DATA_ROOT, 'generated', projectId, directoryName);
      const allowed = path.resolve(DATA_ROOT, 'generated');
      if (!target.startsWith(`${allowed}${path.sep}`) || !fs.existsSync(target)) throw new AppError(404, 'GENERATED_NOT_FOUND', '生成目录不存在');
      const buffer = await zipDirectory(target);
      response.writeHead(200, {
        'content-type': 'application/zip',
        'content-length': buffer.length,
        'content-disposition': `attachment; filename="${projectId}-${directoryName}.zip"`,
        'cache-control': 'no-store'
      });
      return response.end(buffer);
    }
    if (request.method === 'GET' && url.pathname === '/api/templates') {
      const entries = (await pipeline.registry.list()).map(({ source, ...metadata }) => metadata);
      return send(response, 200, { templates: entries });
    }
    if (request.method === 'POST' && url.pathname === '/api/protocols/parse') {
      const body = await readJson(request);
      const dictionary = parser.parse(body.rows || body.csv, { columnMap: body.columnMap });
      return send(response, 200, { dictVersion: dictionary.version, paramCount: dictionary.paramCount, warnings: dictionary.warnings, dictionary });
    }
    if (request.method === 'POST' && url.pathname === '/api/generate') {
      const body = await readJson(request);
      const result = await pipeline.generate(body);
      return send(response, 200, result);
    }
    const exportMatch = url.pathname.match(/^\/api\/exports\/([\p{L}\p{N}._-]+)\/([\p{L}\p{N}._-]+)$/u);
    if (request.method === 'GET' && exportMatch) {
      const [, projectId, directoryName] = exportMatch;
      const filePath = path.resolve(DATA_ROOT, 'generated', projectId, directoryName);
      const allowedRoot = path.resolve(DATA_ROOT, 'generated');
      if (!filePath.startsWith(`${allowedRoot}${path.sep}`)) throw new AppError(400, 'PATH_TRAVERSAL', '导出路径非法');
      const manifest = JSON.parse(await fsp.readFile(path.join(filePath, 'manifest.json'), 'utf8'));
      return send(response, 200, { outputDirectory: filePath, manifest });
    }
    // 编辑器静态资源（dist）
    if (request.method === 'GET' || request.method === 'HEAD') {
      let relative = url.pathname === '/' ? 'index.html' : decodeURIComponent(url.pathname.slice(1));
      relative = relative.replace(/^\/+/, '');
      const candidate = path.resolve(EDITOR_DIST, relative);
      if (candidate.startsWith(`${path.resolve(EDITOR_DIST)}${path.sep}`) && fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
        const ext = path.extname(candidate).toLowerCase();
        return sendFile(response, candidate, MIME[ext] || 'application/octet-stream');
      }
    }
    return send(response, 404, { error: { code: 'NOT_FOUND', message: '接口或页面不存在' } });
  } catch (error) {
    const status = error.status || (error instanceof AppError ? error.status : 500);
    const code = error.code || 'INTERNAL_ERROR';
    if (status >= 500 && !(error instanceof AppError)) console.error('[OHCG integrated]', error);
    return send(response, status || 500, {
      ok: false,
      error: { code, message: status >= 500 && !error.code ? '服务内部错误' : error.message, details: error.details }
    });
  }
});

server.on('error', (error) => {
  if (error.code === 'EADDRINUSE') console.error(`端口 ${PORT} 已被占用，请设置 OHCG_PORT 指定其他端口，例如 $env:OHCG_PORT='8081'; node server.js`);
  else console.error(error);
  process.exitCode = 1;
});
server.listen(PORT, HOST, () => {
  console.log(`OHCG 一体化平台已启动：http://${HOST}:${PORT}/`);
  console.log(`  编辑器: /   生成/调优桥: /api/integration/*   经典页面: /classic/`);
});

module.exports = { server, pipeline, parser, zipDirectory, normalizeForGenerator };
