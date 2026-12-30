// @vitest-environment node
import stylelint from 'stylelint'
import { expect, test } from 'vitest'

test.each(['', ' lang="scss"'])(
  'reports invalid declarations in <style scoped%s>',
  async (lang) => {
    const { results } = await stylelint.lint({
      codeFilename: 'Example.vue',
      code: `<style scoped${lang}>\n.privateLabel { colr: red; }\n</style>`,
    })

    expect(results[0].warnings).toMatchObject([
      { line: 2, rule: 'property-no-unknown' },
    ])
  }
)

test('fixes CSS and SCSS blocks without rewriting the template', async () => {
  const code = `\uFEFF<template>
  <span style="color: #ffffff">Test</span>
</template>
<style scoped>
.privateLabel { color: #aabbcc; }
</style>
<style scoped lang="scss">
$size: 2px;

.privateIcon {
  width: $size;
  color: #112233;
}
</style>
`
  const result = await stylelint.lint({
    codeFilename: 'Example.vue',
    code,
    fix: true,
  })

  expect(result.errored).toBe(false)
  expect(result.code).toBe(
    code.replace('#aabbcc', '#abc').replace('#112233', '#123')
  )
})

test('still requires BEM names in global SCSS', async () => {
  const { results } = await stylelint.lint({
    codeFilename: 'example.scss',
    code: '.privateLabel { color: red; }',
  })

  expect(results[0].warnings).toMatchObject([
    { rule: 'selector-class-pattern' },
  ])
})
