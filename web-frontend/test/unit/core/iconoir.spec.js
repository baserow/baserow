// @vitest-environment node
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { expect, test } from 'vitest'

import {
  patchIconoirStrokeWidth,
  splitIconoirCss,
} from '../../../modules/core/iconoir'

test('keeps the selectors extended by Sass and serves every other icon once', () => {
  const require = createRequire(import.meta.url)
  const source = patchIconoirStrokeWidth(
    readFileSync(require.resolve('iconoir/css/iconoir.css'), 'utf8')
  )
  const { scss, css } = splitIconoirCss(source)

  expect(scss).toContain('[class^=')
  expect(scss).toContain('.iconoir-nav-arrow-left::before')
  expect(scss).toContain('.iconoir-nav-arrow-right::before')
  expect(css).toContain('Copyright')
  expect(css).toContain('.iconoir-plus::before')
  expect(css).not.toContain('.iconoir-nav-arrow-left::before')
  expect(scss).not.toContain('.iconoir-plus::before')

  const rules = (text) => text.match(/\.iconoir-[^{]+::before\{[^}]*\}/g)
  expect([...rules(scss), ...rules(css)].sort()).toEqual(rules(source).sort())
})
