import { test } from 'node:test';
import assert from 'node:assert/strict';
import { demo, dict, clone, validate, parseProtocol } from '../src/domain.js';
import { describeProtocol, replaceDictionary, previousProject } from '../src/protocol.js';

test('删除协议解除所有卡片绑定，保留布局及告警配置，不改变原工程', () => {
  const spec = clone(demo);
  const extra = clone(spec.cards[0].components[0]);
  extra.id = 'extra';
  extra.binding.paramId = 'P-1026';
  spec.cards.push({ name: '第二页', size: '2x2', components: [extra] });
  const before = clone(spec);
  const result = replaceDictionary(spec, { version:'1.0.0', params:[] });
  assert.equal(result.detached, 3);
  assert.deepEqual(before, spec);
  assert.equal(describeProtocol(result.dict).status, '未导入');
  for (const card of before.cards) for (const c of card.components) {
    c.binding.paramId = '';
    delete c.binding.range;
  }
  assert.deepEqual(result.spec, before);
  assert.deepEqual(validate(result.spec, result.dict).map(e=>e.rule), ['V-04','V-04','V-04']);
  assert.equal(dict.params.length, 17);
});

test('替换时保留相同编号，新增字典不会擅自绑定空组件', () => {
  const changed = replaceDictionary(demo, { version:dict.version, params:[dict.params[0]] }, 'one.csv');
  assert.equal(describeProtocol(changed.dict,changed.fileName).name, 'one.csv');
  assert.equal(changed.detached,1);
  const restored = replaceDictionary(changed.spec, dict);
  assert.equal(describeProtocol(restored.dict).status, '内置');
  assert.deepEqual(restored.spec.cards[0].components.map(c=>c.binding.paramId), ['P-1024','']);
});

test('恢复版本时同步恢复协议和文件名，兼容旧版工程', () => {
  const old = { spec:demo, dict, fileName:'station.csv' };
  const empty = replaceDictionary(demo, { version:dict.version, params:[] });
  const restored = previousProject({...empty,versions:[old]});
  assert.deepEqual(restored.dict, dict);
  assert.equal(restored.fileName,'station.csv');
  assert.deepEqual(previousProject({...old,versions:[demo]}).spec,demo);
});

test('空 CSV 不得绕过删除确认', () => {
  assert.ok(parseProtocol([['paramId']],{paramId:0}).errors.length);
});
