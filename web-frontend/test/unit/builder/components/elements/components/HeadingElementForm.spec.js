import { mountSuspended } from '@nuxt/test-utils/runtime'
import HeadingElementForm from '@baserow/modules/builder/components/elements/components/forms/general/HeadingElementForm'

describe('HeadingElementForm', () => {
  let wrapper

  afterEach(() => {
    wrapper?.unmount()
  })

  test('Enter selects the highlighted level even though the form prevents submission', async () => {
    wrapper = await mountSuspended(HeadingElementForm, {
      attachTo: document.body,
      global: {
        provide: {
          workspace: {},
          builder: { theme: {} },
          currentPage: { elements: [] },
          elementPage: { elements: [] },
          mode: 'editing',
        },
        stubs: { InjectedFormulaInput: true, CustomStyleButton: true },
      },
    })
    const dropdown = wrapper.get('.dropdown')
    dropdown.element.focus()
    await dropdown.trigger('keydown', { key: 'ArrowDown' })
    expect(dropdown.get('.dropdown__items').classes()).not.toContain('hidden')
    await dropdown.trigger('keydown', { key: 'Enter' })

    expect(dropdown.get('.dropdown__items').classes()).toContain('hidden')
    expect(wrapper.emitted('values-changed').at(-1)[0].level).toBe(2)
  })
})
