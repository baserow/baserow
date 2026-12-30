import { flushPromises } from '@vue/test-utils'

import { TestApp } from '@baserow/test/helpers/testApp'
import FieldRichTextModal from '@baserow/modules/database/components/view/FieldRichTextModal'
import RichTextEditor from '@baserow/modules/core/components/editor/RichTextEditor'

describe('FieldRichTextModal', () => {
  let testApp

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('Escape in the editor closes the expanded cell only when valid', async () => {
    const wrapper = await testApp.mount(FieldRichTextModal, {
      props: {
        field: { id: 1, name: 'Notes' },
        modelValue: 'Text',
        error: 'Too long',
      },
      global: { stubs: { Teleport: false } },
    })
    wrapper.vm.toggle()
    await flushPromises()
    const input = testApp.body.get('.rich-text-modal .tiptap')
    input.element.focus()
    const escape = () =>
      input.trigger('keydown', { key: 'Escape', keyCode: 27 })
    await escape()
    expect(wrapper.emitted('hidden')).toBeUndefined()
    expect(document.activeElement).toBe(input.element)

    await wrapper.setProps({ error: null })
    await escape()
    expect(wrapper.emitted('hidden')).toHaveLength(1)
  })

  test('appends the editor menu to the body, not inside the modal', async () => {
    const wrapper = await testApp.mount(FieldRichTextModal, {
      props: {
        field: { id: 1, name: 'Notes' },
        modelValue: 'Hello',
      },
    })

    wrapper.vm.toggle()
    await flushPromises()
    await new Promise((resolve) => setTimeout(resolve))

    const modal = wrapper.vm.getTeleportedElement()
    const floatingMenu = document.querySelector(
      '.rich-text-editor__floating-menu'
    )

    expect(floatingMenu).not.toBeNull()
    // Body-level, not inside the positioned modal, so floating-ui positions it correctly.
    expect(document.body.contains(floatingMenu)).toBe(true)
    expect(modal.contains(floatingMenu)).toBe(false)
  })

  test('renders the expanded cell as a single editable textbox', async () => {
    const wrapper = await testApp.mount(FieldRichTextModal, {
      props: { field: { id: 1, name: 'Notes' }, modelValue: 'Cell' },
    })
    wrapper.vm.toggle()
    await flushPromises()

    const modal = wrapper.vm.getTeleportedElement()
    const editors = modal.querySelectorAll('.rich-text-modal [role="textbox"]')
    expect(editors).toHaveLength(1)
    expect(editors[0].getAttribute('contenteditable')).toBe('true')
    expect(editors[0].textContent).toBe('Cell')
  })

  test.each([true, false])(
    'passes enableImages=%s to its editor',
    async (enableImages) => {
      const wrapper = await testApp.mount(FieldRichTextModal, {
        props: {
          field: { id: 1, name: 'Notes' },
          modelValue: 'Hello',
          enableImages,
        },
      })

      wrapper.vm.toggle()
      await flushPromises()

      expect(wrapper.findComponent(RichTextEditor).props('enableImages')).toBe(
        enableImages
      )
    }
  )
})
