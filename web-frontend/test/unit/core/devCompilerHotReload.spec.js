// @vitest-environment node
import { mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import vue from '@vitejs/plugin-vue'
import { createServer } from 'vite'
import { afterAll, beforeAll, describe, expect, test } from 'vitest'

import { devCompiler } from '../../../config/devCompiler'

const require = createRequire(import.meta.url)
// Vue re-renders in place only when the module exports this flag, otherwise it recreates the component.
const keepsState = 'export const _rerender_only'
const optionsScript = `<script>
export default { data: () => ({ label: 'before' }) }
</script>
<template><p>{{ label }}</p></template>`
const setupScript = `<script setup>
const label = 'before'
</script>
<template><p>{{ label }}</p></template>`

describe('Hot reload of the low memory dev server', () => {
  let root
  let server

  beforeAll(async () => {
    root = realpathSync(mkdtempSync(join(tmpdir(), 'dev-compiler-')))
    server = await createServer({
      root,
      configFile: false,
      logLevel: 'silent',
      cacheDir: join(root, '.vite'),
      optimizeDeps: { noDiscovery: true },
      resolve: {
        alias: { vue: require.resolve('vue/dist/vue.runtime.esm-bundler.js') },
      },
      server: { middlewareMode: true, ws: false, watch: null },
      plugins: [vue({ compiler: devCompiler })],
    })
  })

  afterAll(async () => {
    await server?.close()
    rmSync(root, { recursive: true, force: true })
  })

  async function saveEdit(name, source, edited) {
    const file = join(root, `${name}.vue`)
    const url = `/${name}.vue`
    writeFileSync(file, source)
    await server.transformRequest(url)

    writeFileSync(file, edited)
    const plugin = server.config.plugins.find(({ name }) => name === 'vite:vue')
    const updated = await plugin.handleHotUpdate({
      file,
      modules: [...server.moduleGraph.getModulesByFile(file)],
      read: () => edited,
      server,
    })
    updated.forEach((module) => server.moduleGraph.invalidateModule(module))
    const { code } = await server.transformRequest(url)
    return { updated, code }
  }

  test.each([
    ['OptionsScript', optionsScript],
    ['SetupScript', setupScript],
  ])('serves an edited script (%s)', async (name, source) => {
    const { updated, code } = await saveEdit(
      name,
      source,
      source.replace("'before'", "'after'")
    )

    expect(updated).toHaveLength(1)
    expect(code).toContain("'after'")
    expect(code).not.toContain("'before'")
    expect(code).not.toContain(keepsState)
  })

  test('serves the new script when the template changed in the same save', async () => {
    const { code } = await saveEdit(
      'ScriptAndTemplate',
      setupScript,
      setupScript
        .replace("'before'", "'before'\nconst added = 'after'")
        .replace('{{ label }}', '{{ added }}')
    )

    expect(code).toContain("const added = 'after'")
    expect(code).toContain('$setup.added')
  })

  test('serves a script block added next to script setup', async () => {
    const { updated, code } = await saveEdit(
      'AddedScript',
      setupScript,
      `<script>\nexport const added = 'after'\n</script>\n${setupScript}`
    )

    expect(updated).toHaveLength(1)
    expect(code).toContain("const added = 'after'")
  })

  test('keeps the component state when only the template changed', async () => {
    const { code } = await saveEdit(
      'TemplateOnly',
      setupScript,
      setupScript.replace('<p>', '<p>Hello ')
    )

    expect(code).toContain('Hello ')
    expect(code).toContain(keepsState)
  })
})
