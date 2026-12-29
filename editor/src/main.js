import {createApp,ref,computed,onUnmounted,shallowRef,watchEffect} from 'vue/dist/vue.esm-bundler.js';
import {sampleLamp} from './alarm.js';
import {MAX_CARDS_PER_PROJECT,types,dict,demo,clone,validate,csvRows,parseProtocol} from './domain.js';import {api} from './api.js';import './style.css';import {createThemeController} from './theme.js';
import {describeProtocol, replaceDictionary, previousProject} from './protocol.js';
import {UiIcon} from './icons.js';
import {syncDesktop} from './desktop.js';
const themeController=createThemeController();
createApp({components:{UiIcon},setup(){const themeChoice=ref(themeController.choice),spec=ref(clone(demo)),pd=ref(clone(dict)),page=ref('工程管理'),selected=ref('c1'),ci=ref(0),projects=ref([]),name=ref('航天遥测监视'),pid=ref(crypto.randomUUID()),notice=ref(''),dirty=ref(false),preview=ref(false),tick=ref(0),rows=ref([]),mapping=ref({}),parsed=ref(null),imported=ref(false),confirmMsg=ref(''),history=[],future=[];let confirmResolve=null;const card=computed(()=>spec.value.cards[ci.value]),item=computed(()=>card.value.components.find(c=>c.id===selected.value)),errors=computed(()=>validate(spec.value,pd.value));let drag=null;const timer=setInterval(()=>tick.value++,200);onUnmounted(()=>{clearInterval(timer);themeController.dispose()});function changeTheme(value){themeChoice.value=value;themeController.set(value)}
const hasPreviewData=computed(()=>card.value.components.some(c=>c.binding.paramId));
const componentCount=computed(()=>spec.value.cards.reduce((total,c)=>total+c.components.length,0));
function newCard(){
  const index=spec.value.cards.length;
  if(index>=MAX_CARDS_PER_PROJECT)return;
  mark();
  spec.value.cards.push({name:'新卡片 '+(index+1),size:'2x4',components:[]});
  switchCard(index);
  notice.value='';
}
function switchCard(index){
  if(index===ci.value)return;
  ci.value=index;
  selected.value=card.value.components[0]?.id||'';
}
const fileName=ref(''), pendingFile=ref(''), confirmLabel=ref('确定');
const protocol=computed(()=>describeProtocol(pd.value,fileName.value));
const draft=computed(()=>!pd.value.params.length || errors.value.some(e=>e.rule==='V-04'));
function snapshot(){
  return {spec:spec.value,dict:pd.value,fileName:fileName.value};
}
function loadSnapshot(state){
  spec.value=clone(state.spec);
  pd.value=clone(state.dict);
  fileName.value=state.fileName||'';
  resetUpload();
  window.dispatchEvent(new Event('ohcg:protocol-change'));
}
function mark(){
  history.push(JSON.stringify(snapshot()));
  if(history.length>30)history.shift();
  future.length=0;
  dirty.value=true;
}
function undo(redo=false){
  const from=redo?future:history,to=redo?history:future;
  if(!from.length)return;
  to.push(JSON.stringify(snapshot()));
  const version=spec.value.specVersion;
  loadSnapshot(JSON.parse(from.pop()));
  spec.value.specVersion=version;
  ci.value=Math.min(ci.value,spec.value.cards.length-1);
  dirty.value=true;
  notice.value=redo?'已重做':'已撤销';
}
function add(type,x=.05,y=.05){if(card.value.components.length>=12)return;mark();const id=crypto.randomUUID();card.value.components.push({id,type,rect:{x:Math.min(.7,x),y:Math.min(.75,y),w:.28,h:.22},binding:{paramId:'',decimals:1,refreshLevel:5}});selected.value=id}function down(e,c,resize=false){if(preview.value)return;selected.value=c.id;mark();const bounds=e.currentTarget.closest('.canvas').getBoundingClientRect();drag={x:e.clientX,y:e.clientY,r:clone(c.rect),c,bounds,resize};e.preventDefault()}
// 按文字、内边距和图形的最小高度反推画布高度，不改变导入的相对坐标。
function minWidgetHeight(type){
  if(type==='alarmLamp')return 104;
  if(type==='timelineCurve')return 124;
  if(type==='commandButton')return 116;
  if(type==='gaugeDashboard'||type==='alarmBar')return 100;
  return 88;
}
const canvasStyle=computed(()=>{
  const {size,components}=card.value;
  let minHeight=size==='4x4'?400:300;
  for(const c of components){
    // 拖动缩放下限为 8%，限制手工输入空值或极小值时的画布高度。
    minHeight=Math.max(minHeight,minWidgetHeight(c.type)/Math.max(.08,Number(c.rect.h)||0));
  }
  return {aspectRatio:size==='2x4'?'2':size==='2x2'?'1':'1.3','--content-height':Math.ceil(minHeight)+'px'};
});
function move(e){
  if(!drag||preview.value)return;
  const {r,c,bounds,resize}=drag;
  const dx=(e.clientX-drag.x)/bounds.width,dy=(e.clientY-drag.y)/bounds.height;
  if(resize){
    c.rect.w=Math.max(.08,Math.min(1-r.x,r.w+dx));
    const minH=Math.max(.08,minWidgetHeight(c.type)/bounds.height);
    c.rect.h=Math.min(1-r.y,Math.max(minH,r.h+dy));
  }else{
    c.rect.x=Math.max(0,Math.min(1-r.w,r.x+dx));
    c.rect.y=Math.max(0,Math.min(1-r.h,r.y+dy));
  }
}
window.addEventListener('pointermove',move);window.addEventListener('pointerup',()=>drag=null);window.addEventListener('keydown',(e)=>{if((e.key==='Delete'||e.key==='Backspace')&&page.value==='装配画布'&&!preview.value){const t=(e.target?.tagName||'').toLowerCase();if(['input','textarea','select'].includes(t)||e.target?.isContentEditable)return;if(item.value){e.preventDefault();remove();}}});
const desktopAvailable = import.meta.env.MODE === 'harmony';
const desktopTargets=ref([]);
function sendToDesktop(prefix='',target=''){
  desktopTargets.value=[];
  if (draft.value || errors.value.length) {
    notice.value='请先完成参数绑定并修正画布错误';
    return;
  }
  try {
    if (!prefix && !target) {
      const slots=JSON.parse(window.OHCGNative.listWidgets());
      if (slots.length>1) {
        desktopTargets.value=slots;
        return;
      }
      target=slots[0]?.id || '';
    }
    const count=syncDesktop({projectId:pid.value,spec:spec.value,dict:pd.value,cardIndex:ci.value,name:name.value},tick.value,target);
    notice.value=prefix+(count
      ? (prefix ? '已更新本工程的 '+count+' 张桌面卡片' : '已发送「'+(card.value.name||'卡片 '+(ci.value+1))+'」到桌面')
      : '已准备好桌面内容，请添加工作台卡片或在预览中选择同步目标');
  } catch(e) {
    notice.value=prefix+'桌面同步失败，'+e.message;
  }
}
async function save(){
  // 未绑定的组件允许作为本机草稿保存，其他校验错误仍需修复。
  const blocking=errors.value.filter(e=>e.rule!=='V-04');
  if(blocking.length){
    notice.value='请先在装配画布修正 '+blocking.length+' 项校验错误';
    document.querySelector('.validation')?.scrollIntoView({behavior:'smooth',block:'center'});
    return;
  }
  try{
    const parts=spec.value.specVersion.split('.');
    parts[2]++;
    const next=clone(spec.value);
    next.specVersion=parts.join('.');
    const old=projects.value.find(p=>p.id===pid.value);
    const versions=old?[...(old.versions||[]),{spec:old.spec,dict:old.dict,fileName:old.fileName||''}]:[];
    await api.save({...snapshot(),id:pid.value,name:name.value,spec:next,draft:draft.value,
      updated:new Date().toISOString(),versions});
    spec.value=next;
    dirty.value=false;
    projects.value=await api.list();
    notice.value=draft.value?'已保存本机草稿，完成参数绑定后可导出':'已保存新版本';
    if (desktopAvailable && !draft.value) sendToDesktop('已保存新版本，');
  }catch(e){notice.value='保存失败：'+e.message}
}
async function open(p,restore=false){
  if(dirty.value&&!await askConfirm('放弃未保存的修改？'))return;
  pid.value=p.id;
  name.value=p.name;
  loadSnapshot(restore?previousProject(p):p);
  ci.value=0;
  selected.value=card.value.components[0]?.id||'';
  history.length=0;
  future.length=0;
  dirty.value=restore;
  notice.value=restore?'已恢复上一版本，请保存修改':'';
  preview.value=false;
  page.value='装配画布';
}
async function fresh(){
  await open({id:crypto.randomUUID(),name:'航天遥测监视',spec:demo,dict});
}
function askConfirm(message,label='确定'){
  return new Promise(resolve=>{
    confirmLabel.value=label;
    confirmMsg.value=message;
    confirmResolve=resolve;
  });
}
function answerConfirm(ok){const r=confirmResolve;confirmResolve=null;confirmMsg.value='';if(r)r(ok)}
async function download(data,file){
  let requested=false;
  try{
    const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
    const a=document.createElement('a');
    a.href=url;
    a.download=file;
    a.click();
    requested=true;
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }catch(e){ /* 仍可尝试保存到电脑 */ }
  if(import.meta.env.MODE==='harmony' && document.documentElement.dataset.connection==='offline'){
    notice.value=requested?'已请求本机下载，请查看下载提示':'无法下载，请先保存工程';
    return;
  }
  try{
    const r=await fetch('/api/integration/export',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({fileName:file,data})});
    const j=await r.json();
    if(!r.ok||!j.ok)throw Error((j.error&&j.error.message)||('HTTP '+r.status));
    notice.value='已导出到电脑：'+j.path;
    setTimeout(()=>window.scrollTo({top:0,behavior:'smooth'}),50)
  }catch(e){notice.value='未能导出到电脑：'+e.message}
}

const csvInput=ref(null);
function resetUpload(){
  if(csvInput.value)csvInput.value.value='';
  pendingFile.value='';
  imported.value=false;
  rows.value=[];
  parsed.value=null;
}
async function upload(e){
  const file=e.target.files[0];
  if(!file)return;
  resetUpload();
  try{
    const data=csvRows((await file.text()).replace(/^\uFEFF/,''));
    if(data.length<2)throw Error('CSV 需要表头和至少一行参数');
    mapping.value=Object.fromEntries(['paramId','name','unit','min','max','samplePeriod','dataType','sourceColumn'].map(k=>[k,data[0].indexOf(k)]));
    pendingFile.value=file.name;
    rows.value=data;
    notice.value='';
  }catch(x){notice.value=x.message}
}
function parse(){parsed.value=parseProtocol(rows.value,mapping.value)}
function applyProtocol(next,message){
  mark();
  loadSnapshot(next);
  notice.value=message+(next.detached?'，已解除 '+next.detached+' 个组件的绑定':'')+'。请保存修改。';
}
function accept(){
  if(!parsed.value||parsed.value.errors.length)return;
  applyProtocol(replaceDictionary(spec.value,parsed.value.dict,pendingFile.value),'已导入 '+parsed.value.dict.params.length+' 个参数');
  imported.value=true;
}
async function deleteProtocol(){
  if(!pd.value.params.length)return;
  const next=replaceDictionary(spec.value,{version:pd.value.version,params:[]});
  const message='确定删除当前协议吗？将清空本工程的 '+pd.value.params.length+' 个参数，解除 '+next.detached+' 个组件的绑定。画布布局、原始 CSV 文件和其他工程均保留。';
  if(await askConfirm(message,'确认删除'))applyProtocol(next,'已删除协议');
}
async function restoreDefault(){
  const next=replaceDictionary(spec.value,dict);
  const message='恢复内置的 '+dict.params.length+' 个参数？保留相同编号的绑定，解除 '+next.detached+' 个不匹配的绑定。';
  if(await askConfirm(message,'确认恢复'))applyProtocol(next,'已恢复默认协议');
}
function bind(paramId){
  mark();
  const binding=item.value.binding;
  binding.paramId=paramId;
  const p=pd.value.params.find(p=>p.paramId===paramId);
  if(p)binding.range=clone(p.range);
  else delete binding.range;
}
const lamps=shallowRef(new Map());
let lastSamples=new Map();
watchEffect(()=>{
  const now=performance.now();
  const next=new Map();
  for(const c of card.value?.components||[]){
    if(c.type!=='alarmLamp')continue;
    const param=pd.value.params.find(p=>p.paramId===c.binding.paramId);
    const sample=sampleLamp(lastSamples.get(c),param,c.alarm,param?val(c):null,now);
    next.set(c,sample);
  }
  lastSamples=next;
  lamps.value=next;
});
function val(c){const p=pd.value.params.find(p=>p.paramId===c.binding.paramId);const r=c.binding.range||p?.range||{min:0,max:100};return r.min+(r.max-r.min)*(.5+.35*Math.sin(Math.floor(tick.value*Math.min(c.binding.refreshLevel,5)/5)/6))}function remove(){if(!item.value)return;const idx=card.value.components.findIndex(c=>c.id===selected.value);mark();card.value.components=card.value.components.filter(c=>c.id!==selected.value);selected.value=card.value.components[Math.min(idx,card.value.components.length-1)]?.id||'';notice.value='已删除所选组件，可点「撤销」恢复'}api.list().then(x=>projects.value=x);window.addEventListener('beforeunload',e=>{if(dirty.value){e.preventDefault();e.returnValue=''}});window.__OHCG_EDITOR__={getState:()=>({spec:clone(spec.value),dict:clone(pd.value),name:name.value,projectId:pid.value,cardIndex:ci.value,page:page.value}),setState:(next)=>{if(next&&next.spec){spec.value=clone(next.spec);if(next.name)name.value=next.name;if(Number.isInteger(next.cardIndex))ci.value=Math.max(0,Math.min(spec.value.cards.length-1,next.cardIndex));selected.value=spec.value.cards[ci.value]?.components[0]?.id||'';history.length=0;future.length=0;dirty.value=true;notice.value=next.notice||'已回写调优描述';page.value=next.page||'装配画布';preview.value=false;}},refreshProjects:async()=>{projects.value=await api.list()},getVersion:()=>spec.value.specVersion};return {MAX_CARDS_PER_PROJECT,componentCount,desktopAvailable,desktopTargets,sendToDesktop,switchCard,hasPreviewData,lamps,canvasStyle,protocol,csvInput,pendingFile,resetUpload,deleteProtocol,restoreDefault,confirmLabel,draft,pid,types,themeChoice,changeTheme,spec,pd,page,selected,ci,projects,name,notice,dirty,preview,imported,confirmMsg,answerConfirm,rows,mapping,parsed,card,item,errors,mark,undo,add,down,save,open,fresh,download,upload,parse,accept,bind,val,remove,drop(e){e.preventDefault();if(preview.value)return;const b=e.currentTarget.getBoundingClientRect();add(e.dataTransfer.getData('text/plain'),(e.clientX-b.left)/b.width,(e.clientY-b.top)/b.height)},async importSpec(e){try{const s=JSON.parse(await e.target.files[0].text());const es=validate(s,pd.value);if(es.length)throw Error(es.map(e=>e.message).join('；'));mark();spec.value=s;notice.value='已导入 '+s.cards.length+' 张卡片，尚未保存';ci.value=0;selected.value=s.cards[0].components[0]?.id;preview.value=false;page.value='装配画布'}catch(x){notice.value=x.message}},async deleteProject(p){if(await askConfirm('确认删除工程 '+p.name+'？')){localStorage.removeItem('ohcg:'+p.id);projects.value=await api.list()}},newCard,alarm(){mark();item.value.alarm={low:5,high:28,level:2,debounceMs:800}}}},template:`
<header>
  <div class="brand">
    <svg viewBox="0 0 40 40" width="36" height="36" aria-hidden="true">
      <rect width="40" height="40" rx="11" fill="#2358ba"/>
      <path fill="#b2ceff" d="M5 28 28 6 15 29z"/>
      <path fill="white" d="M12 31 32 10 25 32l-5-7z"/>
    </svg>
    <b>OHCG</b><span>航天地面终端 · 服务卡片编辑器</span>
  </div>
  <nav aria-label="主导航">
    <button v-for="p in ['工程管理','协议导入','装配画布','预览联调']" :key="p"
      @click="page=p;preview=p==='预览联调';if(p==='协议导入')resetUpload()" :class="{active:page===p}" :aria-current="page===p?'page':undefined">
      <ui-icon :name="p"/>{{p}}
    </button>
  </nav>
  <div class="header-actions">
    <span class="environment-badge">本地模式 · API 12</span>
    <label class="appearance"><ui-icon name="theme"/>
      <select class="theme-select" aria-label="外观模式" :value="themeChoice" @change="changeTheme($event.target.value)">
        <option value="system">跟随系统</option><option value="light">浅色</option><option value="dark">深色</option>
      </select>
    </label>
  </div>
</header>
<div class="toolbar preview-toolbar" v-if="page==='预览联调'">
  <button @click="page='装配画布';preview=false"><ui-icon name="装配画布"/>返回装配画布</button>
  <button class="primary save-btn" @click="save"><ui-icon name="save"/>{{draft?'保存草稿':'保存新版本'}}</button>
  <button class="export" :disabled="draft||!!errors.length" @click="download(spec,'CardSpec.json')"><ui-icon name="download"/>导出 CardSpec</button>
</div>
<div class="toolbar assembly-toolbar" v-else-if="page==='装配画布'">
  <label class="project-name">工程名称<input v-model="name" @input="dirty=true" aria-label="工程名称"></label>
  <span class="version-pill">v{{spec.specVersion}} · {{dirty?'未保存':projects.some(p=>p.id===pid)?'已保存':'示例'}}</span>
  <button class="primary save-btn" @click="save"><ui-icon name="save"/>{{draft?'保存草稿':'保存新版本'}}</button>
  <button @click="undo()"><ui-icon name="undo"/>撤销</button>
  <button @click="undo(true)"><ui-icon name="redo"/>重做</button>
  <button class="export export-btn" :disabled="draft||!!errors.length" @click="download(spec,'CardSpec.json')"><ui-icon name="download"/>导出 CardSpec</button>
  <button class="import-btn" @click="$refs.specFile.click()"><ui-icon name="upload"/>导入描述</button>
</div>
<input ref="specFile" type="file" accept=".json" hidden @change="importSpec">
<p v-if="notice" class="notice" role="status">{{notice}}</p>
<div v-if="desktopTargets.length" class="ohcg-confirm-mask" @click.self="desktopTargets=[]" @keydown.esc="desktopTargets=[]">
  <section class="ohcg-confirm-box desktop-picker" role="dialog" aria-modal="true" aria-labelledby="desktop-target-title">
    <h3 id="desktop-target-title">将「{{card.name||'卡片 '+(ci+1)}}」同步到哪一张？</h3>
    <p>按桌面卡片左上角的编号选择</p>
    <button v-for="slot in desktopTargets" :key="slot.id" @click="sendToDesktop('',slot.id)">
      <strong>{{slot.number}}</strong>
      <span>{{slot.title||'尚未绑定'}}<small>{{slot.projectName}}</small></span>
    </button>
    <button class="cancel-sync" @click="desktopTargets=[]">取消</button>
  </section>
</div>
<main v-if="page==='工程管理'" class="projects">
  <section class="project-intro">
    <h1>卡片工程</h1>
    <p>为航天地面终端装配遥测卡片，配置参数与告警规则。</p>
    <div class="actions">
      <button class="primary" @click="fresh"><ui-icon name="plus"/>新建工程</button>
      <button @click="$refs.specFile.click()"><ui-icon name="upload"/>导入描述</button>
    </div>
  </section>
  <h2>本地工程 <small>{{projects.length}}</small></h2>
  <section v-if="!projects.length" class="empty">
    <ui-icon name="工程管理"/>
    <h3>还没有保存的工程</h3>
    <p>新建工程后，点击“保存新版本”即可在这里重新打开。</p>
    <button @click="page='装配画布'"><ui-icon name="装配画布"/>{{dirty?'继续编辑':'查看示例画布'}}</button>
  </section>
  <article v-for="p in projects" :key="p.id">
    <ui-icon name="工程管理"/>
    <div class="project-info"><h3>{{p.name}}<small v-if="p.draft"> · 草稿</small></h3>
      <p>描述 v{{p.spec.specVersion}}　字典 v{{p.dict.version}}　{{new Date(p.updated).toLocaleString('zh-CN')}}</p>
    </div>
    <div class="actions">
      <button @click="open(p)">打开</button>
      <button v-if="p.versions?.length" @click="open(p,true)">恢复上一版本</button>
      <button class="danger" @click="deleteProject(p)">删除</button>
    </div>
  </article>
</main>
<main v-else-if="page==='协议导入'" class="projects">
  <h1>协议导入</h1>
  <section class="protocol-panel" aria-label="当前协议">
    <div class="protocol-title">
      <h2>当前协议</h2><span>{{protocol.status}}</span>
    </div>
    <strong>{{protocol.name}}</strong>
    <p>{{pd.params.length}} 个参数 · {{name}}</p>
    <input hidden ref="csvInput" type="file" accept=".csv" @change="upload">
    <div class="protocol-actions">
      <button class="primary" @click="csvInput.click()"><ui-icon name="upload"/>{{pd.params.length?'重新导入':'选择文件'}}</button>
      <button @click="restoreDefault" :disabled="protocol.status==='内置'">恢复默认协议</button>
      <button class="danger" @click="deleteProtocol" :disabled="!pd.params.length">删除协议</button>
    </div>
    <div v-if="dirty" class="protocol-save">
      <span>当前工程有未保存的修改</span>
      <button @click="save">{{draft?'保存草稿':'保存新版本'}}</button>
    </div>
  </section>
  <p v-if="!imported&&!rows.length" class="protocol-help">{{pd.params.length?'选择本地 CSV，核对后再替换当前协议。':'请先导入 CSV 或恢复默认协议，再到画布绑定参数。'}}</p>
  <template v-if="!imported">
    <template v-if="rows.length">
      <h2>核对列映射</h2>
      <p class="protocol-help">待导入 · {{pendingFile}}</p>
      <label v-for="(_,key) in mapping">{{key}}<select v-model.number="mapping[key]" @change="parsed=null"><option :value="-1">未选择</option><option v-for="(h,i) in rows[0]" :value="i">{{h}}</option></select></label>
      <button @click="parse">解析与差异预览</button>
      <template v-if="parsed">
        <h2>确认参数字典</h2><p>原 {{pd.params.length}} 项 → 新 {{parsed.dict.params.length}} 项。替换后会解除不匹配的绑定。</p><p class="error" v-for="e in parsed.errors">{{e}}</p><pre>{{parsed.dict}}</pre>
        <button :disabled="!!parsed.errors.length" @click="accept">确认替换字典</button>
      </template>
    </template>
  </template>
  <section v-else class="import-success">
    <h2>导入成功</h2>
    <p>参数字典已更新：当前共 {{pd.params.length}} 个参数。</p>
    <div class="actions">
      <button @click="download(pd,'ParamDict.json')"><ui-icon name="download"/>导出参数字典</button>
      <button class="primary" @click="imported=false;page='装配画布';preview=false"><ui-icon name="装配画布"/>进入装配画布</button>
    </div>
  </section>
</main>
<main v-else class="editor" :class="{previewing:preview}">
<aside v-if="!preview" class="library">
  <div class="lib-group lib-components">
    <h3>航天组件</h3>
    <div class="lib-buttons">
      <button v-for="(label,type) in types" draggable="true" @dragstart="$event.dataTransfer.setData('text/plain',type)" @click="add(type)"><ui-icon :name="type"/>{{label}}</button>
    </div>
  </div>
  <div class="lib-group lib-cards">
    <h3>卡片 {{spec.cards.length}} / {{MAX_CARDS_PER_PROJECT}}</h3>
    <div class="card-controls">
      <select v-if="spec.cards.length>3" class="card-choice" aria-label="切换卡片" :key="spec.cards.length" :value="ci" @change="switchCard(Number($event.target.value))">
        <option v-for="(c,i) in spec.cards" :key="i" :value="i">{{i+1}} · {{c.name||'未命名卡片'}}</option>
      </select>
      <div v-else class="lib-buttons">
        <button v-for="(c,i) in spec.cards" :key="i" @click="switchCard(i)" :aria-pressed="ci===i"><ui-icon name="card"/>{{c.name||'卡片 '+(i+1)}}</button>
      </div>
      <button class="add-card" @click="newCard" :disabled="spec.cards.length>=MAX_CARDS_PER_PROJECT"><ui-icon name="plus"/>添加卡片</button>
    </div>
  </div>
  <p>拖入组件后，在右侧配置参数。未绑定的组件可保存为草稿。</p>
</aside>
<section class="workspace">
<template v-if="preview">
  <select v-if="spec.cards.length>3" class="card-choice preview-choice" aria-label="切换卡片" :value="ci" @change="switchCard(Number($event.target.value))">
    <option v-for="(c,i) in spec.cards" :key="i" :value="i">{{i+1}} / {{spec.cards.length}} · {{c.name||'未命名卡片'}}</option>
  </select>
  <div v-else-if="spec.cards.length>1" class="preview-switch" role="group" aria-label="切换卡片">
    <button v-for="(c,i) in spec.cards" :key="i" :aria-pressed="ci===i" @click="switchCard(i)">
      <ui-icon name="card"/>{{c.name||'卡片 '+(i+1)}}
    </button>
  </div>
  <div class="preview-heading">
    <h1>{{card.name||'卡片 '+(ci+1)}}</h1>
    <button v-if="desktopAvailable" class="sync-desktop" :disabled="draft||!!errors.length" @click="sendToDesktop()">同步到桌面</button>
    <span>{{(card.size||'4x4').replace('x','×')}}</span>
  </div>
</template>
<div v-else class="canvasbar">
  <input v-model="card.name" @change="mark">
  <select v-model="card.size" @change="mark"><option>2x4</option><option>2x2</option><option>4x4</option></select>
  <span>相对坐标画布</span>
  <button class="danger" :disabled="!item" @click="remove">删除所选组件</button>
</div>
<div class="canvas" :class="{readonly:preview}" aria-label="卡片画布" :style="canvasStyle" @dragover.prevent @drop="drop">
<div v-for="c in card.components" :key="c.id" class="component" :tabindex="preview?null:0" @keydown.enter="!preview&&(selected=c.id)" @keydown.space.prevent="!preview&&(selected=c.id)" :class="{selected:!preview&&selected===c.id,'lamp-widget':c.type==='alarmLamp',alarm:c.type!=='alarmLamp'&&c.binding.paramId&&c.alarm&&(val(c)>c.alarm.high||val(c)<c.alarm.low)}" :aria-label="types[c.type]+' '+(pd.params.find(p=>p.paramId===c.binding.paramId)?.name||'未绑定参数')" :style="{left:c.rect.x*100+'%',top:c.rect.y*100+'%',width:c.rect.w*100+'%',height:c.rect.h*100+'%'}" @pointerdown="down($event,c)">
  <ui-icon class="chosen" name="check" v-if="!preview&&selected===c.id"/>
  <template v-if="c.type==='alarmLamp'">
    <strong>{{pd.params.find(p=>p.paramId===c.binding.paramId)?.name||'告警指示灯'}}</strong>
    <i class="signal-light" :data-tone="lamps.get(c).tone" aria-hidden="true"></i>
    <span role="status">{{lamps.get(c).label}}</span>
  </template>
  <template v-else>
  <small>{{types[c.type]}}<em v-if="c.binding.paramId&&c.alarm&&(val(c)>c.alarm.high||val(c)<c.alarm.low)"> · 越限</em></small>
  <strong>{{pd.params.find(p=>p.paramId===c.binding.paramId)?.name||'未绑定参数'}}</strong>
  <span v-if="!c.binding.paramId">—</span>
  <template v-else>
    <svg v-if="c.type==='timelineCurve'" class="trend" viewBox="0 0 203 50" preserveAspectRatio="none">
      <polyline fill="none" stroke="var(--accent)" stroke-width="2" vector-effect="non-scaling-stroke" :points="Array.from({length:30},(_,i)=>i*7+','+(25+18*Math.sin(i/3+val(c)))).join(' ')"/>
    </svg>
    <progress v-else-if="c.type==='gaugeDashboard'||c.type==='alarmBar'" :value="val(c)-(c.binding.range?.min||0)" :max="(c.binding.range?.max||100)-(c.binding.range?.min||0)"></progress>
    <button v-else-if="c.type==='commandButton'" @pointerdown.stop @click="notice='本地预览：指令操作仅作展示'">执行指令</button>
    <span>{{val(c).toFixed(c.binding.decimals||0)}} {{pd.params.find(p=>p.paramId===c.binding.paramId)?.unit}}</span>
  </template>
  </template>
  <i v-if="!preview" class="resize" @pointerdown.stop="down($event,c,true)">◢</i>
</div>
</div>
<p v-if="preview" class="preview-note" :class="{running:hasPreviewData}">
  {{hasPreviewData?'模拟数据运行中 · 未连接终端':card.components.length?'尚未绑定遥测参数':'当前卡片暂无组件'}}
</p>
<section v-else class="validation" :class="{invalid:errors.length}" aria-live="polite"><h3>描述校验 <span :class="errors.length?'status-error':'status-ok'">{{errors.length?'待修正 '+errors.length+' 项':'已通过'}}</span></h3><p v-if="draft">可保存本机草稿。请先导入协议并绑定参数，再导出或生成。</p><p v-else-if="!errors.length">当前描述可以保存和导出。</p>
<p v-if="componentCount>12" class="status-error">工程已有 {{componentCount}} 个组件。生成和仿真前，请将所有卡片的组件总数减至 12 个以内。</p>
<button v-for="e in errors" class="error-item" @click="selected=card.components[Number(e.path.split('.')[3])]?.id">{{e.rule}} · {{e.path}} · {{e.message}}</button></section></section>
<aside v-if="item&&!preview"><h3><ui-icon name="settings"/>属性与参数绑定</h3><p class="selected-label">正在编辑 · {{types[item.type]}} · {{item.id.slice(0,8)}}</p>
<label>组件类型<select v-model="item.type" @change="mark"><option v-for="(v,k) in types" :value="k">{{v}}</option></select></label>
<label>遥测参数<select  :value="item.binding.paramId" :disabled="!pd.params.length" @change="bind($event.target.value)"><option value="">{{pd.params.length?'请选择':'请先导入协议'}}</option><option v-for="p in pd.params" :value="p.paramId">{{p.paramId}} {{p.name}}</option></select></label>
<div class="field-grid">
<label v-for="k in ['x','y','w','h']">{{({x:'横坐标',y:'纵坐标',w:'宽度',h:'高度'})[k]}}<input type="number" min="0" max="1" step="0.01" v-model.number="item.rect[k]" @focus="mark"></label>
<label v-for="k in (item.type==='alarmLamp'?['refreshLevel']:['decimals','refreshLevel'])">{{k==='decimals'?'小数位':'刷新频率'}}<input type="number" v-model.number="item.binding[k]" @focus="mark"></label><template v-if="item.binding.range">
<label v-for="k in ['min','max']">{{k==='min'?'量程下限':'量程上限'}}<input type="number" v-model.number="item.binding.range[k]" @focus="mark"></label></template></div><h3><ui-icon name="alarmLamp"/>告警规则</h3>
<div v-if="item.type==='alarmLamp'" class="lamp-legend">
  <span v-for="(label,index) in ['正常','一级','二级','三级','四级']" :key="label"><i class="signal-light" :data-tone="index?'level-'+index:'normal'"></i>{{label}}</span>
</div>
<button v-if="!item.alarm" @click="alarm">启用告警</button><template v-else>
<div class="field-grid">
<label v-for="k in ['low','high','level','debounceMs']">{{{low:'下限',high:'上限',level:'等级 1—4',debounceMs:'防抖毫秒'}[k]}}<input type="number" v-model.number="item.alarm[k]" @focus="mark"></label></div><p v-if="item.type==='alarmLamp'">连续越限达到防抖时长后，按设定等级亮灯。回到范围内即恢复绿灯。预览使用模拟数据。</p><p v-else>越限显示“越限”标记；防抖时长写入描述。</p>
<button @click="mark();delete item.alarm">移除告警</button></template>
<button @click="mark();card.components.push(card.components.splice(card.components.indexOf(item),1)[0])">置于顶层</button>
<button @click="mark();item.rect.x=0">左对齐</button>
<button class="danger" @click="remove">删除组件</button></aside></main><div v-if="confirmMsg" class="ohcg-confirm-mask" role="dialog" aria-modal="true"><div class="ohcg-confirm-box"><p>{{confirmMsg}}</p><div class="ohcg-confirm-actions"><button @click="answerConfirm(false)">取消</button><button class="primary" :class="{destructive:confirmLabel==='确认删除'}" @click="answerConfirm(true)">{{confirmLabel}}</button></div></div></div><footer><span v-if="page!=='工程管理'">参数 {{pd.params.length}}　卡片 {{spec.cards.length}}　</span>工程数据保存在本机</footer>`}).mount('#app');
