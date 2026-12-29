import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import * as nodeModule from 'node:module';
import { desktopPayload } from '../src/desktop.js';
import { clone, demo, dict, MAX_CARDS_PER_PROJECT, validate } from '../src/domain.js';

const state = () => {
  const spec = clone(demo);
  const second = spec.cards[0].components.pop();
  spec.cards.push({name:'舱内环境',size:'2x2',components:[second]});
  return {name:'航天遥测监视',projectId:'project-a',cardIndex:1,spec,dict};
};

test('编辑器和描述结构允许 10 张卡片，拒绝第 11 张', async () => {
  const schema = JSON.parse(await readFile(new URL('../common-contract/cardspec.schema.json', import.meta.url)));
  const spec = JSON.parse(await readFile(new URL('../../test-data/OHCG-05-TenCards.json', import.meta.url)));
  assert.equal(MAX_CARDS_PER_PROJECT, 10);
  assert.equal(schema.properties.cards.maxItems, 10);
  assert.equal(spec.cards.length, 10);
  assert.deepEqual(validate(spec, dict), []);
  const payload = JSON.parse(desktopPayload({ ...state(), spec, cardIndex: 9 }));
  assert.equal(payload.cards.length, 10);
  assert.equal(payload.cards[payload.selected].title, '整流器热控');
  spec.cards.push({ name: '超出上限', size: '2x2', components: [] });
  assert.ok(validate(spec, dict).some(e => e.rule === 'V-03' && e.path === 'cards'));
});

test('同步整个工程，保留两张设计各自的布局、量程和告警，仅指定一个目标', () => {
  const src = state();
  const original = clone(src);
  const data = JSON.parse(desktopPayload(src,10,3000,'987654321012345678'));
  assert.equal(data.projectId,'project-a');
  assert.equal(data.selected,1);
  assert.equal(data.target,'987654321012345678');
  assert.deepEqual(data.cards.map(c=>c.title),['电源分系统','舱内环境']);
  const gauge = data.cards[0].components[0];
  const lamp = data.cards[1].components[0];
  assert.equal(gauge.unit,'V');
  assert.equal(gauge.x,0.04);
  assert.equal(gauge.alarm,false);
  assert.equal(lamp.name,'载荷温度');
  assert.equal(lamp.low,5);
  assert.equal(lamp.high,28);
  assert.equal(lamp.min,-40);
  assert.equal(lamp.debounceMs,800);
  assert.equal(data.cards[0].origin,1000);
  assert.deepEqual(src,original);
});

test('普通保存不指定换卡目标，未绑定的其他卡片不会覆盖桌面', () => {
  const src = state();
  assert.equal(JSON.parse(desktopPayload(src)).target,'');
  src.spec.cards[0].components[0].binding.paramId = '';
  assert.throws(()=>desktopPayload(src), /绑定/);
});

// Exercise the actual platform-independent ArkTS modules without a device.
const arkTest = { skip: !nodeModule.stripTypeScriptTypes && '当前 Node 版本不支持直接加载 ArkTS' };
async function widgetModule(name) {
  const file = new URL('../../harmonyos-emulator-app/entry/src/main/ets/widget/' + name + '.ets', import.meta.url);
  const source = await readFile(file, 'utf8');
  const code = nodeModule.stripTypeScriptTypes(source.replace("import { WidgetConfig }", "import type { WidgetConfig }"));
  return import('data:text/javascript;base64,' + Buffer.from(code).toString('base64'));
}

test('桌面可绑定第十张设计，保存其他卡片时保留绑定', arkTest, async () => {
  const bindings = await widgetModule('DesktopBindings');
  assert.equal(bindings.MAX_CARDS_PER_PROJECT, MAX_CARDS_PER_PROJECT);
  const slots = [];
  const project = { projectId: 'a', selected: 0, cards: Array.from({ length: 10 }, () => ({})) };
  for (let i = 0; i < 10; i++) {
    bindings.assignWidget(slots, bindings.attachWidget(slots, String(i + 1)), project);
  }
  assert.deepEqual(slots.map(s => s.index), [0,1,2,3,4,5,6,7,8,9]);
  bindings.applyProject(slots, { ...project, target: '2', selected: 9 });
  bindings.applyProject(slots, project);
  assert.equal(slots[1].index, 9);
  assert.equal(slots[9].index, 9);
});

test('桌面分配三张不同设计，保存保留选择，手动改绑只切换目标', arkTest, async () => {
  const { attachWidget, assignWidget, applyProject } = await widgetModule('DesktopBindings');
  const src = state();
  src.spec.cards.push({ ...clone(src.spec.cards[0]), name: '测控链路' });
  const project = JSON.parse(desktopPayload({ ...src, cardIndex: 0 }));
  const slots = [];
  const indices = () => slots.map(slot => slot.index);
  for (const id of ['a', 'b', 'c']) assignWidget(slots, attachWidget(slots, id), project);
  assert.deepEqual(indices(), [0, 1, 2]);
  applyProject(slots, { ...project, selected: 2 });
  assert.deepEqual(indices(), [0, 1, 2]);
  applyProject(slots, { ...project, selected: 2, target: 'b' });
  assert.deepEqual(indices(), [0, 2, 2]);
  applyProject(slots, { ...project, projectId: 'other', selected: 1, target: 'c' });
  applyProject(slots, { ...project, cards: project.cards.slice(0, 2) });
  assert.deepEqual(indices(), [0, 1, 1]);
  assert.equal(slots[2].projectId, 'other');
  slots.splice(1, 1);
  assert.throws(() => applyProject(slots, { ...project, target: 'b' }), /已移除/);
  assert.equal(attachWidget(slots, 'd').number, 2);
});

test('同一张桌面卡片过一分钟产生新模拟读数，设计和版本保持不变', arkTest, async () => {
  const { renderDesktop } = await widgetModule('DesktopModel');
  const { cards } = JSON.parse(desktopPayload(state(), 0, 1000));
  const before = renderDesktop(cards[0], 1000);
  const after = renderDesktop(cards[0], 61000);
  assert.equal(after.title, before.title);
  assert.equal(after.version, before.version);
  assert.notEqual(after.items[0].value, before.items[0].value);
});
