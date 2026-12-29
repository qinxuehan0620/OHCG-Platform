import fs from 'node:fs';
const css = fs.readFileSync(new URL('./src/style.css', import.meta.url), 'utf8');
const blocks = [...css.matchAll(/:root(?:\[data-theme=dark\])?\{([^}]*)\}/g)];
if (blocks.length < 2) throw Error('缺少浅色或深色变量');
const parse = source => Object.fromEntries([...source.matchAll(/(--[a-z-]+):([^;]+)(?:;|$)/g)].map(([, key, value]) => [key, value.trim()]));
const expand = value => /^#[0-9a-f]{3}$/i.test(value) ? '#' + [...value.slice(1)].map(c => c + c).join('') : value;
const themes = { light: parse(blocks[0][1]), dark: { ...parse(blocks[0][1]), ...parse(blocks[1][1]) } };
function luminance(hex) {
  const channels = hex.slice(1).match(/../g).map(x => parseInt(x, 16) / 255).map(x => x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4);
  return .2126 * channels[0] + .7152 * channels[1] + .0722 * channels[2];
}
const pairs = [['--text', '--surface'], ['--muted', '--surface'], ['--accent', '--surface'], ['--accent', '--accent-soft'], ['--danger', '--danger-soft'], ['--on-accent', '--accent'], ['--text', '--widget']];
for (const [mode, colors] of Object.entries(themes)) {
  for (const [foreground, background] of pairs) {
    const a = expand(colors[foreground]), b = expand(colors[background]);
    if (!/^#[a-f\d]{6}$/i.test(a) || !/^#[a-f\d]{6}$/i.test(b)) throw Error(`${mode}: ${foreground} 或 ${background} 颜色无效`);
    const x = luminance(a), y = luminance(b), ratio = (Math.max(x, y) + .05) / (Math.min(x, y) + .05);
    console.log(`${mode}: ${foreground}/${background} ${ratio.toFixed(2)}:1`);
    if (ratio < 4.5) process.exitCode = 1;
  }
}
