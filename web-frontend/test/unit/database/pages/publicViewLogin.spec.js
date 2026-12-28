import { flushPromises } from '@vue/test-utils'

import { TestApp } from '@baserow/test/helpers/testApp'
import PublicViewLogin from '@baserow/modules/database/pages/publicViewLogin'

describe('Public view login page', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(() => testApp.afterEach())

  test('encodes the slug when authenticating', async () => {
    testApp.mock.onPost().reply(401)
    const page = await testApp.mount(PublicViewLogin, {
      // By name, because the route's path doesn't match a slug like this.
      route: {
        name: 'database-public-view-auth',
        params: { slug: 'a/b?c=' },
      },
    })

    await page.find('input[type="password"]').setValue('password')
    await page.find('form').trigger('submit')
    await flushPromises()

    expect(testApp.mock.history.post.map(({ url }) => url)).toEqual([
      '/database/views/a%2Fb%3Fc%3D/public/auth/',
    ])
  })
})
