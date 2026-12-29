'use strict';

// HTTP entry for the OHCG platform. It serves the browser editor and exposes
// health, template, protocol parsing, generation, and export APIs.

const http = require('node:http');
const path = require('node:path');
const fs = require('node:fs/promises');
const { URL } = require('node:url');
const { GenerationPipeline } = require('./generator/pipeline');
const { ProtocolParser } = require('./generator/protocol-parser');
const { AppError } = require('./generator/errors');

const port = Number(process.env.OHCG_PORT || 8080);
const host = process.env.OHCG_HOST || '127.0.0.1';
const rootDirectory = path.resolve(process.env.OHCG_DATA_DIR || path.join(__dirname, '..', 'data'));
const templateDirectory = path.resolve(process.env.OHCG_TEMPLATE_DIR || path.join(__dirname, 'templates'));
const webDirectory = path.resolve(path.join(__dirname, '..', 'web'));
const pipeline = new GenerationPipeline({ rootDirectory, templateDirectory });
const parser = new ProtocolParser();

function send(response, status, payload, headers = {}) {
  response.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', ...headers });
  response.end(JSON.stringify(payload));
}

async function readJson(request, limit = 4 * 1024 * 1024) {
  let size = 0;
  const chunks = [];
  for await (const chunk of request) {
    size += chunk.length;
    if (size > limit) throw new AppError(413, 'BODY_TOO_LARGE', '请求体超过 4 MiB');
    chunks.push(chunk);
  }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')); }
  catch { throw new AppError(400, 'INVALID_JSON', '请求体必须是合法 JSON'); }
}

const server = http.createServer(async (request, response) => {
  const url = new URL(request.url, `http://${request.headers.host || 'localhost'}`);
  try {
    if (request.method === 'GET' && (url.pathname === '/' || url.pathname === '/index.html')) { response.writeHead(200, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' }); return response.end(await fs.readFile(path.join(webDirectory, 'index.html'))); }
    if (request.method === 'GET' && url.pathname === '/health') return send(response, 200, { status: 'ok', service: 'ohcg-generator', nodeVersion: process.version, sdkVersion: '12' });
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
      const filePath = path.resolve(rootDirectory, 'generated', projectId, directoryName);
      const allowedRoot = path.resolve(rootDirectory, 'generated');
      if (!filePath.startsWith(`${allowedRoot}${path.sep}`)) throw new AppError(400, 'PATH_TRAVERSAL', '导出路径非法');
      const manifest = JSON.parse(await fs.readFile(path.join(filePath, 'manifest.json'), 'utf8'));
      return send(response, 200, { outputDirectory: filePath, manifest });
    }
    return send(response, 404, { error: { code: 'NOT_FOUND', message: '接口不存在' } });
  } catch (error) {
    const status = error.status || (error.code === 'PROTOCOL_INVALID' ? 422 : 500);
    return send(response, status, { error: { code: error.code || 'INTERNAL_ERROR', message: error.message, details: error.details } });
  }
});

server.listen(port, host, () => console.log(`OHCG generator listening at http://${host}:${port}`));
server.on('error', (error) => { console.error(error); process.exitCode = 1; });

module.exports = { server, pipeline, parser };

