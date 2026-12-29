import { test } from 'node:test';
import assert from 'node:assert/strict';
import { sampleLamp } from '../src/alarm.js';

const param = { paramId:'P-1033' };
const rule = { low:0, high:80, level:2, debounceMs:800 };

test('状态灯在边界值保持正常，四个等级有各自的颜色和文字', () => {
  for (const value of [0,80]) assert.equal(sampleLamp(null,param,rule,value,0).tone,'normal');
  for (const level of [1,2,3,4]) {
    const result=sampleLamp(null,param,{...rule,level,debounceMs:0},81,0);
    assert.equal(result.tone,'level-'+level);
    assert.equal(result.label,'一二三四'[level-1]+'级告警');
  }
});

test('持续越限达到防抖时间后亮灯，恢复正常或改变规则时重新计时', () => {
  const pending=sampleLamp(null,param,rule,83,100);
  assert.equal(sampleLamp(pending,param,rule,83,899).label,'越限确认中');
  const active=sampleLamp(pending,param,rule,84,900);
  assert.equal(active.label,'二级告警');
  const normal=sampleLamp(active,param,rule,75,901);
  assert.equal(normal.label,'正常');
  assert.equal(sampleLamp(normal,param,rule,83,1000).tone,'idle');
  assert.equal(sampleLamp(active,param,rule,-2,1000).tone,'idle');
  assert.equal(sampleLamp(active,param,{...rule,high:81},83,1000).tone,'idle');
  assert.equal(sampleLamp(active,{paramId:'P-1025'},rule,83,1000).tone,'idle');
});

test('未绑定、规则关闭、无数据及无效配置都不会误报正常', () => {
  assert.equal(sampleLamp(null,null,rule,0,0).label,'未绑定参数');
  assert.equal(sampleLamp(null,param,null,0,0).label,'未启用告警');
  assert.equal(sampleLamp(null,param,rule,NaN,0).label,'等待数据');
  assert.equal(sampleLamp(null,param,{...rule,level:5},0,0).label,'规则无效');
});
