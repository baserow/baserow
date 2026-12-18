import MagicString from 'magic-string'

// Registries are initialized on every route. During SSR we only need the
// components used by the current page. Leave client imports synchronous as
// some components need their refs immediately after mounting (e.g. grid cells).
const registryModule =
  /\/web-frontend\/modules\/.*(?:Types|viewFilters|plugins)\.js$/

export const viteLazyRegistryComponents = {
  name: 'baserow:lazy-registry-components',
  apply: 'serve',
  enforce: 'pre',
  async transform(code, id, options) {
    if (
      !options?.ssr ||
      !registryModule.test(id) ||
      id.includes('/node_modules/')
    ) {
      return
    }

    const imports = this.parse(code).body.filter(
      (node) =>
        node.type === 'ImportDeclaration' &&
        node.specifiers.length === 1 &&
        node.specifiers[0].type === 'ImportDefaultSpecifier' &&
        node.source.value.includes('/components/')
    )
    if (!imports.length) {
      return
    }

    const output = new MagicString(code)
    await Promise.all(
      imports.map(async (node) => {
        const source = node.source.value
        const resolved = await this.resolve(source, id)
        if (!resolved?.id.endsWith('.vue')) {
          return
        }

        const name = node.specifiers[0].local.name
        output.overwrite(
          node.start,
          node.end,
          `const ${name} = __lazyComponent(() => import(${JSON.stringify(source)}));`
        )
      })
    )
    if (output.hasChanged()) {
      output.prepend(
        "import { defineAsyncComponent as __lazyComponent } from 'vue'\n"
      )
      return {
        code: output.toString(),
        map: output.generateMap({ hires: 'boundary' }),
      }
    }
  },
}
