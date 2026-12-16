import { createSSRApp, h, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { TestApp } from '@baserow/test/helpers/testApp'
import FormPageField from '@baserow/modules/database/components/view/form/FormPageField'

describe('FormPageField focus', () => {
  let testApp = null
  let container = null

  beforeEach(() => {
    testApp = new TestApp()
    Element.prototype.scrollIntoView = vi.fn()
  })

  afterEach(async () => {
    delete Element.prototype.scrollIntoView
    container?.remove()
    await testApp.afterEach()
  })

  test('scrolls to the question after a page translator rewrote its label', async () => {
    const pageField = ref(null)
    const createApp = () => {
      const app = createSSRApp({
        render: () =>
          h(FormPageField, {
            ref: pageField,
            slug: 'abc',
            value: '',
            field: {
              field: { id: 1, name: 'Name', type: 'text' },
              name: 'Name',
              field_component: 'default',
              _: { touched: false },
            },
          }),
      })
      const { vueApp } = testApp.nuxtApp
      Object.defineProperties(
        app.config.globalProperties,
        Object.getOwnPropertyDescriptors(vueApp.config.globalProperties)
      )
      return app
    }

    container = document.createElement('div')
    container.innerHTML = await renderToString(createApp())
    const font = document.createElement('font')
    font.textContent = 'Nom'
    container
      .querySelector('.form-view__field-name')
      .firstChild.replaceWith(font)
    document.body.appendChild(container)
    createApp().mount(container)

    pageField.value.focus()

    expect(Element.prototype.scrollIntoView.mock.contexts).toEqual([
      container.querySelector('.form-view__field-wrapper'),
    ])
  })
})
