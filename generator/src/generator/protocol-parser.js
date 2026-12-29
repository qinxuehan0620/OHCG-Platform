'use strict';

// Telemetry protocol importer. It normalizes CSV, TSV, JSON rows, and custom
// column mappings into the parameter dictionary consumed by the generator.

const { DATA_TYPES } = require('./constants');

function splitCsvLine(line, delimiter) {
  const cells = [];
  let cell = '';
  let quoted = false;
  for (let index = 0; index < line.length; index += 1) {
    const char = line[index];
    if (char === '"') {
      if (quoted && line[index + 1] === '"') { cell += '"'; index += 1; }
      else quoted = !quoted;
    } else if (char === delimiter && !quoted) {
      cells.push(cell.trim()); cell = '';
    } else cell += char;
  }
  if (quoted) throw new Error('CSV 引号未闭合');
  cells.push(cell.trim());
  return cells;
}

function parseCsv(text) {
  const lines = text.replace(/^\uFEFF/, '').split(/\r?\n/).filter((line) => line.trim());
  if (lines.length < 2) throw new Error('CSV 至少需要表头和一行参数数据');
  const first = lines[0];
  const delimiter = (first.match(/,/g) || []).length >= (first.match(/\t/g) || []).length ? ',' : '\t';
  const headers = splitCsvLine(first, delimiter);
  return lines.slice(1).map((line) => Object.fromEntries(headers.map((header, index) => [header, splitCsvLine(line, delimiter)[index] ?? ''])));
}

function parseRange(value, min, max) {
  if (min !== undefined && min !== '' && max !== undefined && max !== '') return { min: Number(min), max: Number(max) };
  if (typeof value === 'object' && value !== null && Number.isFinite(Number(value.min)) && Number.isFinite(Number(value.max))) return { min: Number(value.min), max: Number(value.max) };
  if (typeof value === 'string') {
    const match = value.trim().match(/^\[?\s*(-?\d+(?:\.\d+)?)\s*(?:\.\.|~|,|至)\s*(-?\d+(?:\.\d+)?)\s*\]?$/);
    if (match) return { min: Number(match[1]), max: Number(match[2]) };
  }
  return null;
}

function inferDataType(value) {
  const normalized = String(value ?? '').trim();
  return DATA_TYPES.includes(normalized) ? normalized : '数值';
}

class ProtocolParser {
  parse(input, options = {}) {
    const rows = Array.isArray(input) ? input : (typeof input === 'string' ? parseCsv(input) : null);
    if (!rows || rows.length === 0) throw new Error('协议内容必须是非空数组或带表头的 CSV 文本');
    if (rows.length > 200) throw new Error('单次协议导入参数不能超过 200 个');
    const map = options.columnMap || {};
    const field = (row, key, aliases) => {
      const explicit = map[key];
      if (explicit && Object.hasOwn(row, explicit)) return row[explicit];
      const match = Object.keys(row).find((name) => aliases.includes(name.trim().toLowerCase()));
      return match === undefined ? undefined : row[match];
    };
    const errors = [];
    const params = rows.map((row, index) => {
      const rowNumber = index + 2;
      const paramId = String(field(row, 'paramId', ['paramid', 'id', '编号', '参数编号', '参数id']) ?? '').trim();
      const name = String(field(row, 'name', ['name', '名称', '参数名称']) ?? '').trim();
      const unit = String(field(row, 'unit', ['unit', '单位']) ?? '').trim();
      const rangeValue = field(row, 'range', ['range', '量程']);
      const range = parseRange(rangeValue, field(row, 'min', ['min', '最小值', '下限']), field(row, 'max', ['max', '最大值', '上限']));
      const samplePeriodValue = field(row, 'samplePeriod', ['sampleperiod', '采样周期', '采样周期(ms)', '周期']);
      const samplePeriod = samplePeriodValue === undefined || samplePeriodValue === '' ? 200 : Number(samplePeriodValue);
      const dataType = inferDataType(field(row, 'dataType', ['datatype', '数据类型', '类型']));
      if (!/^P-\d{4}$/.test(paramId)) errors.push({ row: rowNumber, field: 'paramId', message: '参数编号应符合 P-四位数字格式' });
      if (!name) errors.push({ row: rowNumber, field: 'name', message: '参数名称不能为空' });
      if (!range || !Number.isFinite(range.min) || !Number.isFinite(range.max) || range.min >= range.max) errors.push({ row: rowNumber, field: 'range', message: '量程缺失或无效，必须满足 min < max' });
      if (!Number.isInteger(samplePeriod) || samplePeriod <= 0) errors.push({ row: rowNumber, field: 'samplePeriod', message: '采样周期必须为正整数毫秒' });
      return { paramId, name, unit, range, samplePeriod, dataType, sourceColumn: map.name || 'name' };
    });
    const ids = new Set();
    params.forEach((param, index) => {
      if (ids.has(param.paramId)) errors.push({ row: index + 2, field: 'paramId', message: `参数编号重复：${param.paramId}` });
      ids.add(param.paramId);
    });
    if (errors.length) {
      const error = new Error(`协议解析失败，共 ${errors.length} 项错误`);
      error.code = 'PROTOCOL_INVALID'; error.details = errors;
      throw error;
    }
    return { version: `dict-${Date.now().toString(36)}`, params, paramCount: params.length, warnings: [] };
  }

  diff(previous, next) {
    const oldParams = new Map((previous && previous.params || []).map((param) => [param.paramId, param]));
    const newParams = new Map((next && next.params || []).map((param) => [param.paramId, param]));
    const added = [...newParams.values()].filter((param) => !oldParams.has(param.paramId));
    const missing = [...oldParams.values()].filter((param) => !newParams.has(param.paramId));
    const changed = [...newParams.values()].filter((param) => oldParams.has(param.paramId) && JSON.stringify(oldParams.get(param.paramId)) !== JSON.stringify(param));
    return { added, changed, missing };
  }
}

module.exports = { ProtocolParser, parseCsv };
