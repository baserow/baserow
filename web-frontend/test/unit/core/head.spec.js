import { appHead } from '#build/nuxt.config.mjs'
import { useHead, useNuxtApp } from '#imports'
import { expect, onTestFinished, test, vi } from 'vitest'

test('Nuxt supplies one zoomable viewport separate from the charset', () => {
  const viewports = appHead.meta.filter((meta) => meta.name === 'viewport')
  expect(viewports).toHaveLength(1)
  expect(viewports[0].content).toContain('width=device-width')
  expect(viewports[0].content).not.toMatch(/maximum-scale|user-scalable/i)
  expect(viewports[0]).not.toHaveProperty('charset')
  expect(appHead.meta).toContainEqual({ charset: 'utf-8' })
  expect(appHead.meta).toContainEqual(
    expect.objectContaining({ name: 'format-detection' })
  )
})

test('a published page can override the language until its head is removed', async () => {
  const { locale } = useNuxtApp().$i18n
  const original = locale.value
  onTestFinished(() => {
    locale.value = original
  })

  const pageHead = useHead({ htmlAttrs: { lang: 'fr-CA' } })
  try {
    locale.value = 'de'
    await vi.waitFor(() => expect(document.documentElement.lang).toBe('fr-CA'))
  } finally {
    pageHead.dispose()
  }
  await vi.waitFor(() => expect(document.documentElement.lang).toBe('de'))
})
