import { createSSRApp, h, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { TestApp } from '@baserow/test/helpers/testApp'
import head from '@baserow/modules/core/head'
import RowEditFieldBoolean from '@baserow/modules/database/components/row/RowEditFieldBoolean'

describe('RowEditFieldBoolean', () => {
  let testApp = null
  let container = null

  beforeAll(() => {
    head.script.forEach((script) => new Function(script.innerHTML)())
  })

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    container?.remove()
    await testApp.afterEach()
  })

  const createApp = (value) => {
    const app = createSSRApp({
      render: () =>
        h(RowEditFieldBoolean, {
          field: { id: 1, name: 'Can we contact you?', type: 'boolean' },
          value: value.value,
          readOnly: false,
          onUpdate: (newValue) => (value.value = newValue),
        }),
    })
    const { vueApp } = testApp.nuxtApp
    Object.defineProperties(
      app.config.globalProperties,
      Object.getOwnPropertyDescriptors(vueApp.config.globalProperties)
    )
    return app
  }

  test.each([
    ['unticked', true, false],
    ['ticked', false, true],
  ])(
    'keeps the answer %s before hydration',
    async (action, initial, answered) => {
      container = document.createElement('div')
      container.innerHTML = await renderToString(createApp(ref(initial)))
      document.body.appendChild(container)
      const checkbox = container.querySelector('input')
      checkbox.click()

      const value = ref(initial)
      createApp(value).mount(container)
      await Promise.resolve()

      expect(value.value).toBe(answered)
      expect(checkbox.checked).toBe(answered)
    }
  )
})
