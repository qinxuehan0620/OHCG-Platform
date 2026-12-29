'use strict';

// Central generation coordinator: validates input, selects templates, renders
// ArkTS fragments, assembles the project, and returns deterministic metadata.

const path = require('node:path');
const fs = require('node:fs/promises');
const { SpecValidator } = require('./validator');
const { TemplateRegistry, TemplateMatcher } = require('./template-registry');
const { FragmentRenderer } = require('./fragment-renderer');
const { ProjectAssembler } = require('./assembler');
const { sha256, stableJson, safeSegment } = require('./util');
const { AppError } = require('./errors');

class GenerationPipeline {
  constructor({ rootDirectory, templateDirectory }) {
    this.rootDirectory = path.resolve(rootDirectory);
    this.templateDirectory = path.resolve(templateDirectory);
    this.validator = new SpecValidator();
    this.registry = new TemplateRegistry(this.templateDirectory);
    this.matcher = new TemplateMatcher(this.registry);
    this.renderer = new FragmentRenderer();
    this.assembler = new ProjectAssembler(this.renderer);
    this.idempotentResults = new Map();
    this.inflight = new Map();
  }

  async generate(request) {
    if (!request || typeof request !== 'object') throw new AppError(400, 'INVALID_REQUEST', '请求体必须为 JSON 对象');
    let projectId;
    try { projectId = safeSegment(request.projectId, 'projectId'); }
    catch (error) { throw new AppError(400, error.code || 'INVALID_PROJECT_ID', error.message); }
    const specVersion = request.specVersion;
    const sdkVersion = String(request.sdkVersion || '12');
    if (sdkVersion !== '12') throw new AppError(400, 'UNSUPPORTED_SDK', '当前生成器仅支持 OpenHarmony SDK API 12');

    let spec = request.spec;
    if (!spec && typeof request.specPath === 'string') {
      const candidate = path.resolve(this.rootDirectory, projectId, request.specPath);
      if (!candidate.startsWith(`${path.join(this.rootDirectory, projectId)}${path.sep}`)) throw new AppError(400, 'PATH_TRAVERSAL', 'specPath 超出工程目录');
      try { spec = JSON.parse(await fs.readFile(candidate, 'utf8')); }
      catch (error) { throw new AppError(404, 'SPEC_NOT_FOUND', `无法读取卡片描述：${error.message}`); }
    }
    if (!spec) throw new AppError(400, 'MISSING_SPEC', '请求必须提供 spec 或 specPath');
    if (specVersion && spec.specVersion !== specVersion) throw new AppError(409, 'SPEC_VERSION_MISMATCH', '请求版本号与描述中的 specVersion 不一致');
    const dictionary = request.dictionary || { version: 'unversioned', params: [] };
    const templateVersion = request.templateVersion || 'current';
    const idempotencyKey = [projectId, spec.specVersion, sdkVersion, templateVersion].join('|');
    if (this.idempotentResults.has(idempotencyKey)) return { ...this.idempotentResults.get(idempotencyKey), reused: true };
    if (this.inflight.has(idempotencyKey)) return { ...(await this.inflight.get(idempotencyKey)), reused: true };

    const task = this._generate({ projectId, spec, dictionary, sdkVersion, templateVersion, idempotencyKey });
    this.inflight.set(idempotencyKey, task);
    try {
      const result = await task;
      this.idempotentResults.set(idempotencyKey, result);
      return result;
    } finally { this.inflight.delete(idempotencyKey); }
  }

  async _generate({ projectId, spec, dictionary, sdkVersion, templateVersion, idempotencyKey }) {
    // S1: take an immutable input snapshot and validate it.
    const snapshot = JSON.parse(JSON.stringify(spec));
    const validation = this.validator.validate(snapshot, dictionary, { maxRefresh: 10, applyRefreshCap: true });
    if (!validation.valid) throw new AppError(422, 'SPEC_INVALID', '卡片描述校验未通过', { issues: validation.issues, warnings: validation.warnings });

    // S2-S3: resolve all SDK-compatible templates before writing any result.
    const matches = [];
    for (const card of snapshot.cards) {
      for (const component of card.components) {
        const match = await this.matcher.match(component.type, sdkVersion, templateVersion === 'current' ? undefined : templateVersion, snapshot.globalPolicy && snapshot.globalPolicy.fallback || 'text');
        if (!match.template) throw new AppError(500, 'NO_FALLBACK_TEMPLATE', '模板库缺少目标模板与通用降级模板');
        matches.push(match);
      }
    }
    // S4-S6: render and assemble a deterministic file tree, then checksum it.
    const outputDirectory = path.join(this.rootDirectory, 'generated', projectId, `${snapshot.specVersion}-${sha256(idempotencyKey).slice(0, 12)}`);
    const assembled = await this.assembler.assemble({ outputDirectory, projectId, spec: snapshot, dictionary, matches, templateVersion });
    // S7: return the package location, manifest and content checksum.
    return {
      jobId: sha256(idempotencyKey).slice(0, 24),
      packageUrl: `/api/exports/${encodeURIComponent(projectId)}/${path.basename(outputDirectory)}`,
      outputDirectory,
      manifest: assembled.manifest,
      checksum: assembled.checksum,
      validationWarnings: validation.warnings,
      degraded: matches.filter((match) => match.degraded).map((match) => ({ componentType: match.actualType, reason: match.reason })),
      reused: false
    };
  }
}

module.exports = { GenerationPipeline };
