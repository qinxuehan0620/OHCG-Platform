'use strict';

// Shared immutable limits and supported values used across validation,
// rendering, project generation, and API responses.

const COMPONENT_TYPES = Object.freeze([
  'valuePanel', 'gauge', 'attitude', 'alarmLight',
  'timeSeries', 'statusList', 'text', 'structure',
  // 屈晓然编辑器（common-contract）使用的 8 类语义组件；集成后两种命名都可直接生成。
  'gaugeDashboard', 'alarmLamp', 'alarmBar', 'timelineCurve',
  'commandButton', 'statusItem', 'textFallback'
]);

const MAX_CARDS_PER_PROJECT = 10;
const CARD_SIZES = Object.freeze(['2x2', '2x4', '4x4']);
const DATA_TYPES = Object.freeze(['数值', '布尔', '枚举']);

const DEFAULT_TOKENS = Object.freeze({
  color: { foreground: '#1f2937', background: '#ffffff', accent: '#2563eb', warning: '#f59e0b', danger: '#dc2626' },
  fontSize: { title: 16, body: 14, small: 12 },
  spacing: { small: 4, medium: 8, large: 16 },
  radius: { card: 12, control: 6 },
  border: { color: '#d1d5db', width: 1 }
});

module.exports = { COMPONENT_TYPES, CARD_SIZES, DATA_TYPES, DEFAULT_TOKENS, MAX_CARDS_PER_PROJECT };
