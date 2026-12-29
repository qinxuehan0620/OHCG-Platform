import { clone, dict } from './domain.js';

// 文件名只存在工程元数据中，导出的参数字典仍遵守原有契约。
export function describeProtocol(dictionary, fileName) {
  if (!dictionary.params.length) return { status: '未导入', name: '暂无协议' };
  if (fileName) return { status: '已导入', name: fileName };
  if (JSON.stringify(dictionary.params) === JSON.stringify(dict.params)) {
    return { status: '内置', name: '默认遥测协议' };
  }
  return { status: '已导入', name: '自定义协议（旧工程未记录文件名）' };
}

export function replaceDictionary(spec, dictionary, fileName = '') {
  const next = clone(spec);
  const ids = new Set(dictionary.params.map(p => p.paramId));
  let detached = 0;
  for (const card of next.cards) {
    for (const component of card.components) {
      const binding = component.binding;
      if (ids.has(binding.paramId)) continue;
      if (binding.paramId) detached++;
      binding.paramId = '';
      delete binding.range;
    }
  }
  return { spec: next, dict: clone(dictionary), fileName, detached };
}

// 早期版本只保存了 CardSpec，兼容读取时使用该工程当前的字典。
export function previousProject(project) {
  const previous = project.versions.at(-1);
  if (!previous.spec) return { ...project, spec: previous };
  return { ...project, spec: previous.spec, dict: previous.dict, fileName: previous.fileName || '' };
}
