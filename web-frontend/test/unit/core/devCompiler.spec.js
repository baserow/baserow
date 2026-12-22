// @vitest-environment node
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { describe, expect, test } from 'vitest'

import { devCompiler } from '../../../config/devCompiler'

const source = `<template><div>{{ label }}</div></template>
<script setup>
const label = 'Baserow'
</script>
<style scoped>div { color: red; }</style>`

describe('Vue compiler of the low memory dev server', () => {
  test('compiles a component without source maps', () => {
    const { descriptor, errors } = devCompiler.parse(source, {
      filename: 'Example.vue',
      sourceMap: true,
    })
    const script = devCompiler.compileScript(descriptor, {
      id: 'example',
      sourceMap: true,
    })
    const template = devCompiler.compileTemplate({
      id: 'example',
      filename: 'Example.vue',
      source: descriptor.template.content,
      sourceMap: true,
    })

    expect(errors).toEqual([])
    expect(descriptor.template.map).toBeUndefined()
    expect(descriptor.styles[0].map).toBeUndefined()
    expect(script.content).toContain("const label = 'Baserow'")
    expect(script.map).toBeUndefined()
    expect(template.code).toContain('label')
    expect(template.map).toBeUndefined()
  })

  test('drops the template syntax tree and still compiles the template', () => {
    const { descriptor } = devCompiler.parse(source, {
      filename: 'Example.vue',
    })
    const template = devCompiler.compileTemplate({
      id: 'example',
      filename: 'Example.vue',
      source: descriptor.template.content,
      ast: descriptor.template.ast,
    })

    expect(descriptor.template.ast).toBeUndefined()
    expect(template.errors).toEqual([])
    expect(template.code).toContain('label')
  })

  test('keeps the template syntax tree a TypeScript setup script reads', () => {
    const { descriptor } = devCompiler.parse(
      source.replace('<script setup>', '<script setup lang="ts">'),
      { filename: 'Typed.vue' }
    )
    const script = devCompiler.compileScript(descriptor, { id: 'typed' })

    expect(descriptor.template.ast).toBeDefined()
    expect(script.content).toContain("const label = 'Baserow'")
  })

  test('provides every compiler member the Vue plugin reads', () => {
    const require = createRequire(import.meta.url)
    const plugin = readFileSync(require.resolve('@vitejs/plugin-vue'), 'utf8')
    const members = new Set(
      [...plugin.matchAll(/\bcompiler\.(\w+)\(/g)].map((match) => match[1])
    )

    expect(members.size).toBeGreaterThan(3)
    expect(Object.keys(devCompiler)).toEqual(
      expect.arrayContaining([...members])
    )
  })
})
