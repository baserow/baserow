/**
 * Dark mode, opt-in while it is being built: open any page once with `?theme=dark`
 * (or `light`, `system`) and the choice is remembered in localStorage. This script
 * runs in <head> before the first paint, so a dark page never flashes light.
 * Published and previewed application builder sites keep their own look.
 */
export const THEME_STORAGE_KEY = 'baserow_theme'

export const themeScript = `(function () {
  try {
    var key = '${THEME_STORAGE_KEY}';
    var param = new URLSearchParams(location.search).get('theme');
    if (param === 'light' || param === 'dark' || param === 'system') {
      localStorage.setItem(key, param);
    }
    if (/^\\/builder\\/(published|preview)\\//.test(location.pathname)) {
      return;
    }
    var theme = localStorage.getItem(key);
    if (theme === 'system') {
      theme = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    }
    if (theme === 'dark') {
      document.documentElement.setAttribute('data-theme', 'dark');
    }
  } catch (e) {}
})();`
