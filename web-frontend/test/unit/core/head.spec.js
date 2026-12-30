import { appHead } from '#build/nuxt.config.mjs'
import { expect, test } from 'vitest'

test('Nuxt supplies one zoomable viewport separate from the charset', () => {
  const viewports = appHead.meta.filter((meta) => meta.name === 'viewport')
  expect(viewports).toHaveLength(1)
  expect(viewports[0].content).toContain('width=device-width')
  expect(viewports[0].content).not.toMatch(/maximum-scale|user-scalable/i)
  expect(viewports[0]).not.toHaveProperty('charset')
  expect(appHead.meta).toContainEqual({ charset: 'utf-8' })
  expect(
    appHead.meta.filter((meta) => meta.name === 'format-detection')
  ).toHaveLength(1)
})
