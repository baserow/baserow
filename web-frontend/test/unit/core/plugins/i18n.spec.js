import { effectScope } from 'vue'
import { expect, test, vi } from 'vitest'

import i18nPlugin from '@baserow/modules/core/plugins/i18n'

test('uses English fallback when a public page sets the browser locale directly', async () => {
  const { createI18n } = await vi.importActual('vue-i18n')
  const { global: composer } = createI18n({
    legacy: false,
    locale: 'en',
    fallbackLocale: false,
    messages: { en: { placeholder: 'English placeholder' }, fr: {} },
    fallbackWarn: false,
    missingWarn: false,
  })
  const nuxtApp = {
    $i18n: Object.assign(composer, { loadLocaleMessages: vi.fn() }),
    hook: vi.fn(),
  }
  const scope = effectScope()

  try {
    await scope.run(() => i18nPlugin.setup(nuxtApp))
    composer.locale.value = 'fr'

    expect(composer.t('placeholder')).toBe('English placeholder')
  } finally {
    scope.stop()
  }
})
