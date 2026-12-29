const levels = ['正常', '一级告警', '二级告警', '三级告警', '四级告警'];
const inactive = label => ({ tone: 'idle', label });

// 每个组件独立计时。临时状态不写入 CardSpec，也不进入版本历史。
export function sampleLamp(previous, parameter, rule, value, now) {
  if (!parameter) return inactive('未绑定参数');
  if (!rule) return inactive('未启用告警');
  const { low, high, level, debounceMs = 0 } = rule;
  if (!Number.isFinite(low) || !Number.isFinite(high) || low >= high ||
      !Number.isInteger(level) || level < 1 || level > 4 ||
      !Number.isInteger(debounceMs) || debounceMs < 0) return inactive('规则无效');
  if (!Number.isFinite(value)) return inactive('等待数据');
  if (value >= low && value <= high) return { tone:'normal', label:levels[0] };

  // 更换参数、修改规则、由上越限变为下越限时重新计时。
  const key = [parameter.paramId, low, high, level, debounceMs, value > high].join('|');
  const since = previous?.key === key ? previous.since : now;
  if (now - since < debounceMs) return { ...inactive('越限确认中'), key, since };
  return { tone:'level-' + level, label:levels[level], key, since };
}
