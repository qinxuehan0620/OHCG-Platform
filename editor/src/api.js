// UI仅调用适配器。集成时替换此对象，保留业务层。
export const api={async save(project){localStorage.setItem('ohcg:'+project.id,JSON.stringify(project));return {specVersion:project.spec.specVersion}},async list(){return Object.keys(localStorage).filter(k=>k.startsWith('ohcg:')).map(k=>JSON.parse(localStorage.getItem(k)))}};
