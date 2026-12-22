/**
 * Dark mode. The choice (`light`, `dark` or `system`) lives in localStorage and is
 * picked in the account settings, or by opening any page once with `?theme=dark`.
 * The head script below runs before the first paint, so a dark page never flashes
 * light. Published and previewed application builder sites and public forms keep
 * their light look: their owner designs them. Publicly shared views are the same
 * interface as the app, so they follow the visitor: their own choice if this
 * browser has one, otherwise the operating system.
 */
export const THEME_STORAGE_KEY = 'baserow_theme'
export const THEMES = ['system', 'light', 'dark']
export const DEFAULT_THEME = 'light'

const LIGHT_PAGES = '^\\/(builder\\/(published|preview)|form)\\/'
const SHARED_VIEW_PAGES = '^\\/public\\/'

export const themeScript = `(function () {
  try {
    var key = '${THEME_STORAGE_KEY}';
    var param = new URLSearchParams(location.search).get('theme');
    if (param === 'light' || param === 'dark' || param === 'system') {
      localStorage.setItem(key, param);
    }
    if (new RegExp('${LIGHT_PAGES}').test(location.pathname)) {
      return;
    }
    var fallback = new RegExp('${SHARED_VIEW_PAGES}').test(location.pathname)
      ? 'system'
      : null;
    var media = matchMedia('(prefers-color-scheme: dark)');
    var apply = function () {
      var theme = localStorage.getItem(key) || fallback;
      if (theme === 'system') {
        theme = media.matches ? 'dark' : 'light';
      }
      if (theme === 'dark') {
        document.documentElement.setAttribute('data-theme', 'dark');
      } else {
        document.documentElement.removeAttribute('data-theme');
      }
    };
    apply();
    media.addEventListener('change', apply);
  } catch (e) {}
})();`

export function getTheme() {
  try {
    const theme = localStorage.getItem(THEME_STORAGE_KEY)
    return THEMES.includes(theme) ? theme : DEFAULT_THEME
  } catch (e) {
    return DEFAULT_THEME
  }
}

/**
 * Stores the choice and applies it at once, without a reload.
 */
export function setTheme(theme) {
  try {
    localStorage.setItem(THEME_STORAGE_KEY, theme)
  } catch (e) {}
  const dark =
    theme === 'dark' ||
    (theme === 'system' &&
      window.matchMedia('(prefers-color-scheme: dark)').matches)
  if (dark) {
    document.documentElement.setAttribute('data-theme', 'dark')
  } else {
    document.documentElement.removeAttribute('data-theme')
  }
}

export function isDarkTheme() {
  return (
    typeof document !== 'undefined' &&
    document.documentElement.getAttribute('data-theme') === 'dark'
  )
}

/**
 * The current value of a palette colour, for code that paints colours itself
 * instead of through CSS, like charts drawn on a canvas.
 */
export function paletteColor(name) {
  return getComputedStyle(document.documentElement)
    .getPropertyValue(`--palette-${name}`)
    .trim()
}

/**
 * Calls back every time the theme changes. Returns a function that stops it.
 */
export function watchTheme(callback) {
  const observer = new MutationObserver(callback)
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['data-theme'],
  })
  return () => observer.disconnect()
}
