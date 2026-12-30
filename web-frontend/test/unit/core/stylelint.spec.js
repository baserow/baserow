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

test.each(['', ' lang="scss"'])(
  'preserves Vue bindings while fixing CSS values in <style scoped%s>',
  async (lang) => {
    const code = `<style scoped${lang}>
.privateLabel {
  color: v-bind(fgColor);
  border: 1px SOLID v-bind('theme.borderColor') /* comment */;
  padding: calc(2px + v-bind(padSize));
  display: FLEX;
  background-color: v-bind(getColor(bgColor));
  outline-color: v-bind(Window);
}
</style>`
    const options = { codeFilename: 'Example.vue', code }
    const { results } = await stylelint.lint(options)
    expect(results[0].warnings).toMatchObject([
      { line: 4, rule: 'value-keyword-case' },
      { line: 6, rule: 'value-keyword-case' },
    ])

    const fixed = await stylelint.lint({ ...options, fix: true })
    expect(fixed.code).toBe(
      code.replace('SOLID', 'solid').replace('FLEX', 'flex')
    )
  }
)

test.each(['', ' lang="scss"'])(
  'recognizes Vue bindings next to spaces and operators in <style scoped%s>',
  async (lang) => {
    const code = `<style scoped${lang}>
.privateLabel {
  color: v-bind (fgColor);
  padding: max(2*v-bind(padSize), 4px);
  border: 1px SOLID v-bind /* comment */ (getColor(bgColor));
}
</style>`
    const options = { codeFilename: 'Example.vue', code }
    const { results } = await stylelint.lint(options)
    // The compact multiplication still needs formatting by Prettier.
    expect(results[0].warnings).toMatchObject([
      { line: 4, rule: 'scss/operator-no-unspaced' },
      { line: 4, rule: 'scss/operator-no-unspaced' },
      { line: 5, rule: 'value-keyword-case' },
    ])

    const fixed = await stylelint.lint({ ...options, fix: true })
    expect(fixed.code).toBe(code.replace('SOLID', 'solid'))
  }
)

test.each(['Scoped', 'SCOPED', 'sCoped'])(
  'rejects a global <style %s> block even after a scoped block',
  async (attribute) => {
    const code = `<style scoped>.label { color: red; }</style>
<style lang="scss" ${attribute}>.privateIcon { color: blue; }</style>`
    const { results } = await stylelint.lint({
      codeFilename: 'Example.vue',
      code,
    })
    expect(results[0].warnings).toMatchObject([
      { line: 2, text: expect.stringContaining('lowercase scoped') },
    ])
  }
)

const headTemplate = `<template>
  <Head>
    <Style>{{ css }}</Style>
    <Style>.example { color: #aabbcc; }</Style>
  </Head>
</template>`

test('leaves Nuxt Style components alone with or without a stylesheet', async () => {
  for (const style of [
    '',
    '\n<style scoped>.label { color: #112233; }</style>',
  ]) {
    const code = headTemplate + style
    const result = await stylelint.lint({
      codeFilename: 'Example.vue',
      code,
      fix: true,
    })
    expect(result.errored).toBe(false)
    expect(result.code).toBe(code.replace('#112233', '#123'))
  }
})

test('reports the original location of errors after a Nuxt Style component', async () => {
  const code = `${headTemplate}
<style lang="scss" scoped>
.privateLabel { colr: red; }
</style>`
  const { results } = await stylelint.lint({
    codeFilename: 'Example.vue',
    code,
  })
  expect(results[0].warnings).toMatchObject([
    { line: 8, column: 17, rule: 'property-no-unknown' },
  ])
})
