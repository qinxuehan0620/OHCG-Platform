'use strict';

// Deterministic JSON, hashing, safe path handling, text output, and escaping
// helpers used by the generation engine.

const crypto = require('node:crypto');
const fs = require('node:fs/promises');
const path = require('node:path');

function sha256(value) {
  return crypto.createHash('sha256').update(value).digest('hex');
}

function stableJson(value) {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(',')}]`;
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${stableJson(value[key])}`).join(',')}}`;
  }
  return JSON.stringify(value);
}

function safeSegment(value, label = 'name') {
  if (typeof value !== 'string' || !/^[\p{L}\p{N}._-]{1,80}$/u.test(value) || value === '.' || value === '..') {
    const error = new Error(`${label} 只允许中文、字母、数字、点、下划线和连字符`);
    error.code = 'INVALID_PATH_SEGMENT';
    throw error;
  }
  return value;
}

function assertInside(root, target) {
  const relative = path.relative(path.resolve(root), path.resolve(target));
  if (relative === '..' || relative.startsWith(`..${path.sep}`) || path.isAbsolute(relative)) {
    const error = new Error('目标路径超出允许目录');
    error.code = 'PATH_TRAVERSAL';
    throw error;
  }
}

async function writeText(root, relativePath, content) {
  const target = path.resolve(root, relativePath);
  assertInside(root, target);
  await fs.mkdir(path.dirname(target), { recursive: true });
  await fs.writeFile(target, content, 'utf8');
}

async function atomicJson(filename, value) {
  const directory = path.dirname(filename);
  await fs.mkdir(directory, { recursive: true });
  const temporary = `${filename}.${process.pid}.${crypto.randomUUID()}.tmp`;
  await fs.writeFile(temporary, `${JSON.stringify(value, null, 2)}\n`, 'utf8');
  await fs.rename(temporary, filename);
}

function jsonText(value) {
  return `${JSON.stringify(value, null, 2)}\n`;
}

module.exports = { sha256, stableJson, safeSegment, assertInside, writeText, atomicJson, jsonText };
