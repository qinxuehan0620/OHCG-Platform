import { readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { build } from 'vite';

// 复用网页版入口，把脚本、样式和小图标放进同一个 HAP 资源。
const root = fileURLToPath(new URL('./', import.meta.url));
const { output } = await build({
  root,
  mode: 'harmony',
  build: { write: false, assetsInlineLimit: 65536, modulePreload: false }
});
const entry = output.find(item => item.type === 'chunk' && item.isEntry);
const css = output.find(item => item.fileName.endsWith('.css'));
if (!entry || !css || output.some(item => item !== entry && item !== css && item.fileName !== 'index.html')) {
  throw new Error('Unexpected Vite output. Check offline assets before packaging.');
}
const integration = await readFile(new URL('public/integration.js', import.meta.url), 'utf8');
const script = code => code.replace(/<\/script/gi, '<\\/script');
const html = [
  '<!doctype html><html lang="zh-CN" data-harmony><head><meta charset="utf-8">',
  '<meta name="viewport" content="width=device-width,initial-scale=1">',
  '<link rel="icon" href="data:,"><title>OHCG 工作台</title>',
  '<style>', css.source, '</style></head><body><div id="app"></div>',
  '<script type="module">', script(entry.code), '</script>',
  '<script>', script(integration), '</script></body></html>'
].join('');
const target = new URL('../harmonyos-emulator-app/entry/src/main/resources/rawfile/workbench.html', import.meta.url);
await writeFile(target, html);
