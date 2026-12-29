'use strict';

// Versioned template loader and matcher for the supported telemetry component
// types. Metadata and ArkTS template files are loaded as a controlled pair.

const fs = require('node:fs/promises');
const path = require('node:path');
const { COMPONENT_TYPES } = require('./constants');
const { sha256 } = require('./util');

class TemplateRegistry {
  constructor(root) { this.root = path.resolve(root); }

  async list() {
    const entries = [];
    for (const componentType of COMPONENT_TYPES) {
      const directory = path.join(this.root, componentType);
      let files = [];
      try { files = await fs.readdir(directory); } catch (error) { if (error.code !== 'ENOENT') throw error; }
      for (const filename of files.filter((name) => name.endsWith('.ejs'))) {
        const entryFile = path.join(directory, filename);
        const source = await fs.readFile(entryFile, 'utf8');
        let metadata = {};
        try { metadata = JSON.parse(await fs.readFile(entryFile.replace(/\.ejs$/, '.json'), 'utf8')); }
        catch (error) { if (error.code !== 'ENOENT') throw error; }
        entries.push({
          templateId: metadata.templateId || `${componentType}@${path.basename(filename, '.ejs')}`,
          componentType,
          sdkVersion: String(metadata.sdkVersion || '12'),
          entryFile: filename,
          slots: metadata.slots || [],
          styleTokens: metadata.styleTokens || [],
          checksum: sha256(source),
          source
        });
      }
    }
    return entries;
  }

  async resolve(componentType, sdkVersion, requestedVersion) {
    const candidates = (await this.list()).filter((entry) => entry.componentType === componentType);
    const match = candidates.find((entry) => entry.sdkVersion === String(sdkVersion) && (!requestedVersion || entry.templateId === requestedVersion || entry.templateId.endsWith(`@${requestedVersion}`)));
    return match || null;
  }
}

class TemplateMatcher {
  constructor(registry) { this.registry = registry; }

  async match(componentType, sdkVersion, requestedVersion, fallbackType = 'text') {
    const template = await this.registry.resolve(componentType, sdkVersion, requestedVersion);
    if (template) return { template, actualType: componentType, degraded: false };
    const fallback = await this.registry.resolve(fallbackType, sdkVersion);
    return { template: fallback, actualType: fallback ? fallbackType : componentType, degraded: true, reason: `组件 ${componentType} 未找到 SDK ${sdkVersion} 匹配模板，降级为 ${fallbackType}` };
  }
}

module.exports = { TemplateRegistry, TemplateMatcher };
