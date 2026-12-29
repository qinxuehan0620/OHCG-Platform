import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createThemeController, resolveTheme, THEME_KEY } from '../src/theme.js';

test('system theme follows device changes, while manual choice persists', () => {
  let onChange;
  const root = { dataset: {}, style: {} };
  const values = new Map();
  const storage = {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value)
  };
  const media = {
    matches: false,
    addEventListener: (_, listener) => { onChange = listener; },
    removeEventListener: (_, listener) => assert.equal(listener, onChange)
  };
  const controller = createThemeController({ root, storage, media });
  assert.equal(root.dataset.theme, 'light');
  media.matches = true;
  onChange();
  assert.equal(root.dataset.theme, 'dark');
  controller.set('light');
  assert.equal(values.get(THEME_KEY), 'light');
  assert.equal(root.dataset.theme, 'light');
  onChange();
  assert.equal(root.dataset.theme, 'light');
  controller.set('system');
  assert.equal(root.dataset.theme, 'dark');
  assert.equal(root.style.colorScheme, 'dark');
  controller.dispose();
});

test('invalid stored theme and inaccessible storage fall back to system', () => {
  assert.equal(resolveTheme('invalid', true), 'dark');
  const root = { dataset: {}, style: {} };
  const controller = createThemeController({
    root,
    storage: { getItem() { throw Error('blocked'); }, setItem() { throw Error('blocked'); } },
    media: { matches: true }
  });
  assert.equal(root.dataset.theme, 'dark');
  assert.equal(controller.set('light'), 'light');
});
