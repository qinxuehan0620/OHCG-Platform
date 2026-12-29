'use strict';

// CardSpec semantic validator. It protects generation from invalid component
// layouts, missing parameter bindings, illegal alarms, and refresh violations.

const { COMPONENT_TYPES, CARD_SIZES, DATA_TYPES, MAX_CARDS_PER_PROJECT } = require('./constants');

function issue(code, path, message) { return { code, path, message }; }
function isObject(value) { return value !== null && typeof value === 'object' && !Array.isArray(value); }
function finite(value) { return typeof value === 'number' && Number.isFinite(value); }

class SpecValidator {
  validate(spec, dictionary, options = {}) {
    const issues = [];
    const warnings = [];
    const params = new Map((dictionary && Array.isArray(dictionary.params) ? dictionary.params : [])
      .filter((param) => param && typeof param.paramId === 'string').map((param) => [param.paramId, param]));
    const maxRefresh = Number.isInteger(options.maxRefresh) ? Math.max(1, Math.min(10, options.maxRefresh)) : 10;

    if (!isObject(spec)) return { valid: false, issues: [issue('SCHEMA', '$', '卡片描述必须是 JSON 对象')], warnings };
    if (typeof spec.specVersion !== 'string' || !/^\d+\.\d+\.\d+$/.test(spec.specVersion)) {
      issues.push(issue('SCHEMA', '$.specVersion', '描述版本必须符合主版本.次版本.修订号格式'));
    }
    if (String(spec.sdkVersion) !== '12') issues.push(issue('SDK_VERSION', '$.sdkVersion', '目标 SDK 必须固定为 12'));
    if (!Array.isArray(spec.cards) || spec.cards.length < 1 || spec.cards.length > MAX_CARDS_PER_PROJECT) {
      issues.push(issue('V-03', '$.cards', `卡片数量必须为 1 至 ${MAX_CARDS_PER_PROJECT} 张`));
      return { valid: false, issues, warnings };
    }

    const referenced = new Map();
    spec.cards.forEach((card, cardIndex) => {
      const cardPath = `$.cards[${cardIndex}]`;
      if (!isObject(card) || !CARD_SIZES.includes(card.size)) {
        issues.push(issue('SCHEMA', `${cardPath}.size`, `卡片尺寸必须为 ${CARD_SIZES.join(' / ')}`));
      }
      if (!Array.isArray(card && card.components)) {
        issues.push(issue('SCHEMA', `${cardPath}.components`, 'components 必须是数组'));
        return;
      }
      if (card.components.length > 12) issues.push(issue('V-03', `${cardPath}.components`, '单张卡片组件数不能超过 12'));

      card.components.forEach((component, componentIndex) => {
        const componentPath = `${cardPath}.components[${componentIndex}]`;
        if (!isObject(component)) {
          issues.push(issue('SCHEMA', componentPath, '组件必须是 JSON 对象'));
          return;
        }
        if (!COMPONENT_TYPES.includes(component.type)) issues.push(issue('V-01', `${componentPath}.type`, '组件类型不在八类组件白名单中'));
        if (typeof component.id !== 'string' || !component.id.trim()) issues.push(issue('SCHEMA', `${componentPath}.id`, '组件 id 必须为非空字符串'));

        const rect = component.rect;
        if (!isObject(rect) || !['x', 'y', 'w', 'h'].every((key) => finite(rect[key]))) {
          issues.push(issue('V-02', `${componentPath}.rect`, 'rect 必须包含数值 x、y、w、h'));
        } else if (rect.x < 0 || rect.y < 0 || rect.w <= 0 || rect.h <= 0 || rect.x + rect.w > 1 || rect.y + rect.h > 1) {
          issues.push(issue('V-02', `${componentPath}.rect`, '组件相对坐标必须在 [0,1] 且完整位于卡片边界内'));
        }

        const binding = component.binding;
        if (!isObject(binding) || typeof binding.paramId !== 'string') {
          issues.push(issue('V-04', `${componentPath}.binding.paramId`, '必须绑定参数字典中存在的 paramId'));
        } else {
          const param = params.get(binding.paramId);
          if (!param) issues.push(issue('V-04', `${componentPath}.binding.paramId`, `参数 ${binding.paramId} 不存在于参数字典`));
          else referenced.set(binding.paramId, (referenced.get(binding.paramId) || 0) + 1);

          const decimals = binding.decimals === undefined ? 1 : binding.decimals;
          if (!Number.isInteger(decimals) || decimals < 0 || decimals > 3) issues.push(issue('SCHEMA', `${componentPath}.binding.decimals`, '小数位应在 0~3 之间'));

          let refresh = binding.refreshLevel;
          if (refresh === undefined) refresh = spec.globalPolicy && spec.globalPolicy.defaultRefresh !== undefined ? spec.globalPolicy.defaultRefresh : 5;
          if (!Number.isInteger(refresh) || refresh < 1 || refresh > 10) {
            issues.push(issue('V-07', `${componentPath}.binding.refreshLevel`, '刷新等级应在 1~10 之间'));
          } else if (refresh > maxRefresh) {
            warnings.push(issue('V-07', `${componentPath}.binding.refreshLevel`, `刷新等级 ${refresh} 已降级为端侧上限 ${maxRefresh}`));
            if (options.applyRefreshCap) binding.refreshLevel = maxRefresh;
          }

          if (binding.range !== undefined) {
            if (!isObject(binding.range) || !finite(binding.range.min) || !finite(binding.range.max) || binding.range.min >= binding.range.max) {
              issues.push(issue('RANGE', `${componentPath}.binding.range`, '显示量程必须包含有效的 min 和 max，且 min < max'));
            } else if (param && isObject(param.range) && (binding.range.min < param.range.min || binding.range.max > param.range.max)) {
              warnings.push(issue('RANGE_OVERRIDE', `${componentPath}.binding.range`, `显示量程超出参数 ${binding.paramId} 的字典量程；生成清单会记录覆盖`));
            }
          }
          if (param && !DATA_TYPES.includes(param.dataType)) issues.push(issue('DICT_TYPE', `param-dict.params[${binding.paramId}].dataType`, '参数 dataType 仅允许 数值、布尔、枚举'));
        }

        if (component.alarm !== undefined) {
          const alarm = component.alarm;
          const param = isObject(binding) ? params.get(binding.paramId) : null;
          const alarmRange = isObject(binding && binding.range) ? binding.range : param && param.range;
          if (!isObject(alarm) || !finite(alarm.low) || !finite(alarm.high) || alarm.high <= alarm.low) {
            issues.push(issue('V-05', `${componentPath}.alarm`, '告警上限必须大于下限，且均为数值'));
          } else if (!alarmRange || alarm.low < alarmRange.min || alarm.high > alarmRange.max) {
            issues.push(issue('V-05', `${componentPath}.alarm`, '告警上下限必须落在绑定参数量程内'));
          }
          if (isObject(alarm) && (!Number.isInteger(alarm.level) || alarm.level < 1 || alarm.level > 4)) {
            issues.push(issue('V-05', `${componentPath}.alarm.level`, '告警等级必须为 1~4'));
          }
          if (isObject(alarm) && alarm.debounceMs !== undefined && (!Number.isInteger(alarm.debounceMs) || alarm.debounceMs < 0)) {
            issues.push(issue('V-05', `${componentPath}.alarm.debounceMs`, '防抖时长必须为非负整数毫秒'));
          }
        }
      });
    });

    if (referenced.size > 200) issues.push(issue('V-06', '$.cards', `引用参数数 ${referenced.size} 超过 200`));
    const duplicates = [...referenced].filter(([, count]) => count > 1).map(([paramId]) => paramId);
    if (duplicates.length) {
      const explicit = spec.allowParamReuse === true || (isObject(spec.globalPolicy) && spec.globalPolicy.allowParamReuse === true);
      if (!explicit) issues.push(issue('V-06', '$.cards', `参数被多个组件绑定，需显式声明复用：${duplicates.join(', ')}`));
    }

    if (spec.globalPolicy !== undefined) {
      if (!isObject(spec.globalPolicy)) issues.push(issue('SCHEMA', '$.globalPolicy', 'globalPolicy 必须是对象'));
      else {
        const refresh = spec.globalPolicy.defaultRefresh;
        if (refresh !== undefined && (!Number.isInteger(refresh) || refresh < 1 || refresh > 10)) issues.push(issue('V-07', '$.globalPolicy.defaultRefresh', '默认刷新等级应在 1~10 之间'));
        if (spec.globalPolicy.fallback !== undefined && !['text', 'structure'].includes(spec.globalPolicy.fallback)) issues.push(issue('SCHEMA', '$.globalPolicy.fallback', 'fallback 仅允许 text 或 structure'));
      }
    }
    return { valid: issues.length === 0, issues, warnings };
  }
}

module.exports = { SpecValidator };
