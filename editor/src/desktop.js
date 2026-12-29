// A single local sync gives the widget picker all cards in this project.
export function desktopPayload(state, tick = 0, now = Date.now(), target = '') {
  const cards = state.spec.cards;
  if (!cards[state.cardIndex]) throw new Error('请先选择卡片');
  const parameters = new Map(state.dict.params.map(p => [p.paramId, p]));
  return JSON.stringify({
    projectId: state.projectId,
    projectName: state.name,
    selected: state.cardIndex,
    target,
    cards: cards.map((card, index) => ({
      title: card.name || '卡片 ' + (index + 1),
      version: state.spec.specVersion,
      origin: now - tick * 200,
      components: card.components.map(c => {
        const p = parameters.get(c.binding.paramId);
        if (!p) throw new Error('请先绑定遥测参数');
        const range = c.binding.range || p.range;
        const alarm = c.alarm;
        return {
          type: c.type, name: p.name, unit: p.unit || '',
          x: c.rect.x, y: c.rect.y, w: c.rect.w, h: c.rect.h,
          min: range.min, max: range.max, decimals: c.binding.decimals ?? 0,
          rate: Math.min(5, c.binding.refreshLevel),
          low: alarm?.low ?? range.min, high: alarm?.high ?? range.max,
          alarm: !!alarm, level: alarm?.level ?? 1, debounceMs: alarm?.debounceMs ?? 0
        };
      })
    }))
  });
}

export function syncDesktop(state, tick, target) {
  if (!window.OHCGNative?.syncCard) throw new Error('请在鸿蒙工作台中同步桌面卡片');
  const result = JSON.parse(window.OHCGNative.syncCard(desktopPayload(state, tick, Date.now(), target)));
  if (!result.ok) throw new Error(result.message || '桌面卡片同步失败');
  return result.count;
}
