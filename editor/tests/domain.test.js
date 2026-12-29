import {test} from 'node:test';import assert from 'node:assert/strict';import {demo,dict,clone,validate,csvRows,parseProtocol} from '../src/domain.js';
test('设计说明样例通过校验',()=>assert.deepEqual(validate(demo,dict),[]));
for(const [name,edit,rule] of [['越界',s=>s.cards[0].components[0].rect.x=.9,'V-02'],['未知参数',s=>s.cards[0].components[0].binding.paramId='P-9999','V-04'],['告警倒置',s=>s.cards[0].components[1].alarm.low=90,'V-05'],['重复参数',s=>s.cards[0].components[1].binding.paramId='P-1024','V-06'],['重叠',s=>s.cards[0].components[1].rect.x=.1,'布局']])test(name,()=>{const s=clone(demo);edit(s);assert.ok(validate(s,dict).some(e=>e.rule===rule))});
test('CSV支持引号逗号换行与转义',()=>assert.deepEqual(csvRows('a,b\r\n"x,y","z""q"\n'),[['a','b'],['x,y','z"q']]));
test('协议错误定位行号并阻止确认',()=>{const rows=csvRows('paramId,name,min,max,samplePeriod\nP-0001,A,0,10,200\nP-0001,B,0,10,200');const r=parseProtocol(rows,{paramId:0,name:1,min:2,max:3,samplePeriod:4});assert.ok(r.errors[0].includes('第3行'))});
