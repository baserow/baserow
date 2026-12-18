// @vitest-environment node
import { parseAst } from 'vite'
import { describe, expect, test } from 'vitest'

import { viteLazyRegistryComponents } from '../../../config/viteLazyRegistryComponents'

const registry = '/project/web-frontend/modules/database/fieldTypes.js'
const component = "import TextField from './components/TextField'"

const transform = (code, id = registry, ssr = true) =>
  viteLazyRegistryComponents.transform.call(
    {
      parse: parseAst,
      resolve: (path) => ({
        id: path.endsWith('TextField') ? path + '.vue' : path,
      }),
    },
    code,
    id,
    { ssr }
  )

describe('registry components in the dev server', () => {
  test('defers default Vue imports and keeps other imports synchronous', async () => {
    const helpers = "import helpers from './components/helpers.js'"
    const named = "import { columns } from './components/Table.vue'"
    const source = [component, helpers, named, 'export { TextField }'].join(
      '\n'
    )
    const { code, map } = await transform(source)

    expect(code).toContain('defineAsyncComponent')
    expect(code).toContain('import("./components/TextField")')
    expect(code).not.toContain(component)
    expect(code).toContain(helpers)
    expect(code).toContain(named)
    expect(map.mappings).toBeTruthy()
    expect(() => parseAst(code)).not.toThrow()
  })

  test('keeps client imports synchronous', async () => {
    expect(await transform(component, registry, false)).toBeUndefined()
  })

  test.each([
    '/project/web-frontend/modules/database/utils/format.js',
    '/project/web-frontend/modules/database/components/Form.vue',
    '/project/web-frontend/node_modules/example/web-frontend/modules/viewTypes.js',
  ])('skips non registry code in %s', async (id) => {
    expect(await transform(component, id)).toBeUndefined()
  })
})
