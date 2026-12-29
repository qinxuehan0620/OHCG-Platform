export const THEME_KEY = 'ohcg-ui-theme';
export const themeOptions = ['system', 'light', 'dark'];

export function normalizeTheme(value) {
  return themeOptions.includes(value) ? value : 'system';
}

export function resolveTheme(choice, systemIsDark) {
  const normalized = normalizeTheme(choice);
  return normalized === 'system' ? (systemIsDark ? 'dark' : 'light') : normalized;
}

export function createThemeController({ root = document.documentElement, storage = localStorage, media = matchMedia('(prefers-color-scheme: dark)') } = {}) {
  let choice;
  try { choice = normalizeTheme(storage.getItem(THEME_KEY)); }
  catch { choice = 'system'; }

  const apply = () => {
    const effective = resolveTheme(choice, media.matches);
    root.dataset.theme = effective;
    root.style.colorScheme = effective;
    return effective;
  };
  const onSystemChange = () => { if (choice === 'system') apply(); };
  media.addEventListener?.('change', onSystemChange);
  apply();

  return {
    get choice() { return choice; },
    set(value) {
      choice = normalizeTheme(value);
      try { storage.setItem(THEME_KEY, choice); } catch { /* Private browsing can deny storage. */ }
      return apply();
    },
    dispose() { media.removeEventListener?.('change', onSystemChange); }
  };
}
