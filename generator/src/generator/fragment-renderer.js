'use strict';

// Safe ArkTS fragment renderer. Only approved field substitutions are allowed;
// executable template expressions are deliberately rejected.

function escapeArkString(value) {
  return String(value ?? '').replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/\r/g, '\\r').replace(/\n/g, '\\n');
}

function renderEjs(source, context) {
  return source.replace(/<%=\s*([\w.]+)\s*%>/g, (_whole, key) => {
    const value = key.split('.').reduce((current, part) => current == null ? undefined : current[part], context);
    return escapeArkString(value);
  }).replace(/<%[\s\S]*?%>/g, () => {
    throw new Error('模板只允许使用安全的 <%= 字段 %> 插值，不允许执行模板代码');
  });
}

class FragmentRenderer {
  render(template, context) {
    const rendered = renderEjs(template.source, context);
    this.lexCheck(rendered);
    return rendered;
  }

  lexCheck(source) {
    const pairs = new Map([['{', '}'], ['(', ')'], ['[', ']']]);
    const stack = [];
    let quote = null;
    let escaped = false;
    for (let index = 0; index < source.length; index += 1) {
      const char = source[index];
      if (quote) {
        if (escaped) escaped = false;
        else if (char === '\\') escaped = true;
        else if (char === quote) quote = null;
        continue;
      }
      if (char === '"' || char === "'" || char === '`') { quote = char; continue; }
      if (pairs.has(char)) stack.push({ expected: pairs.get(char), index });
      else if (['}', ')', ']'].includes(char)) {
        const open = stack.pop();
        if (!open || open.expected !== char) throw new Error(`ArkTS 模板括号不匹配，位置 ${index}`);
      }
    }
    if (quote || stack.length) throw new Error('ArkTS 模板存在未闭合字符串或括号');
    if (/\b(?:any|unknown)\b/.test(source)) throw new Error('ArkTS 模板不允许使用 any 或 unknown');
    if (/\[["'`]/.test(source)) throw new Error('ArkTS 模板不允许运行时动态属性访问');
    return true;
  }
}

module.exports = { FragmentRenderer, renderEjs, escapeArkString };
